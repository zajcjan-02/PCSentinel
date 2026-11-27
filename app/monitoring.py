import copy
import logging
import threading
import time

import httpx

from .alerts import Alerts
from .disks import Disks
from .gpu import GPU
from .hardware_sensors import HardwareSensors
from .metrics import fresh, mark_stale, metric
from .ollama import ollama_status
from .system import System
from .windows_events import collect_events, physical_disks

log = logging.getLogger('sentinel')


class Monitor:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.client = httpx.Client(trust_env=False, follow_redirects=False)
        self.gpu = GPU()
        self.system = System()
        self.disks = Disks()
        self.sensors = HardwareSensors(self.client)
        self.alerts = Alerts(self.emit)
        self.stop_event = threading.Event()
        self.refresh_event = threading.Event()
        self.lock = threading.Lock()
        self.errors_lock = threading.Lock()
        self.snapshot = None
        self.errors = {}
        self.slow = dict(lhm=dict(status='disabled', sensors=[], mapped={}),
                         windows=dict(status='pending'), physical_disks=dict(status='pending', disks=[]),
                         ollama=dict(status='pending', models=[]))
        self.due = {}
        self.database_status = 'ok'
        self.database_last_write = None
        self.gpu_missing_samples = 0
        self.gpu_missing_reported = False
        self.gpu_missing_last_alert = -1e20
        self.thread = None
        self.optional_thread = None
        self.optional_due = {}

    def emit(self, *args, **kwargs):
        try:
            self.store.event(*args, **kwargs)
        except Exception:
            log.error('Could not record monitoring event', exc_info=True)

    def problem(self, component, message):
        with self.errors_lock:
            previous = self.errors.get(component)
            if previous == message:
                return
            if message:
                self.errors[component] = message
            elif previous:
                self.errors.pop(component, None)
        if message:
            log.warning('%s: %s', component, message)
            self.emit('monitoring', component, 'warning', message)
        elif previous:
            self.emit('monitoring', component, 'info', 'Monitoring recovered', dict(recovery=True))

    def start(self):
        self.optional_thread = threading.Thread(target=self.run_optional, name='sentinel-optional-providers', daemon=True)
        self.optional_thread.start()
        self.thread = threading.Thread(target=self.run, name='sentinel-sampler', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=45)
        if self.optional_thread:
            self.optional_thread.join(timeout=45)
        self.gpu.close()
        self.client.close()

    def run(self):
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                self.sample()
            except Exception as error:
                self.problem('Sampling loop', type(error).__name__ + ': ' + str(error)[:200])
            self.stop_event.wait(max(.05, self.settings.preferences.sample_interval - (time.monotonic() - started)))

    def run_optional(self):
        while not self.stop_event.is_set():
            self.optional()
            self.stop_event.wait(1)

    def optional(self):
        p, now = self.settings.preferences, time.monotonic()
        jobs = [('lhm', 10, lambda: self.sensors.collect(p)),
                ('ollama', 10, lambda: ollama_status(self.client, p)),
                ('windows', 60, collect_events), ('physical_disks', 300, physical_disks)]
        for name, interval, function in jobs:
            if now < self.optional_due.get(name, 0):
                continue
            try:
                value = function()
                value['checked_at'] = time.time()
                with self.lock:
                    self.slow[name] = value
                failed = value.get('status') in {'unavailable', 'backend_failure'}
                self.problem(name, value.get('detail', 'Provider unavailable') if failed else '')
                if name == 'windows':
                    for event in value.get('events', []):
                        self.emit('windows', event['source'], event['severity'], event['message'], event,
                                  ts=event['ts'], dedupe='windows:' + event['source'] + ':' + str(event['record_id']) + ':' + str(event['ts']))
                if name == 'physical_disks':
                    for disk in value.get('disks', []):
                        bad = disk.get('health') not in {'Healthy', 'Unknown', '', None} or any((disk.get(k) or 0) > 0 for k in ('read_errors', 'write_errors'))
                        key = 'disk:' + str(disk.get('id'))
                        previous = self.errors.get(key)
                        if bad and not previous:
                            self.emit('alert', str(disk.get('name', 'Disk')), 'critical', 'Windows reports disk health warnings', disk)
                        self.problem(key, 'Windows disk health warning' if bad else '')
            except Exception as error:
                self.problem(name, type(error).__name__)
            self.optional_due[name] = time.monotonic() + interval

    def sample(self):
        p = self.settings.preferences
        if self.refresh_event.is_set():
            self.gpu.refresh()
            self.optional_due.clear()
            self.refresh_event.clear()
        # Fast sensors are collected before optional providers, and retain their own timestamps.
        started_at = time.time()
        result = dict(ts=started_at)
        for name, function in [('gpu', self.gpu.collect), ('system', self.system.collect), ('storage', self.disks.collect)]:
            try:
                value = function()
                if name == 'system':
                    result.update(value)
                else:
                    result[name] = value
                self.problem(name, value.get('detail', '') if value.get('status') == 'backend_failure' else '')
            except Exception as error:
                result[name] = dict(status='backend_failure', detail=type(error).__name__)
                self.problem(name, 'Collection failed: ' + type(error).__name__)
        with self.lock:
            result.update(copy.deepcopy(self.slow))
        result['ts'] = time.time()
        package = result['lhm'].get('mapped', {}).get('cpu_package')
        if package and package.get('unit') != '°C':
            package = metric(unit='°C', status='unavailable', detail='CPU package mapping must refer to a °C sensor')
        result.setdefault('cpu', {})['temperature'] = package or metric(unit='°C', status='unavailable', detail='CPU temperature unavailable. Connect LibreHardwareMonitor and map an identified package sensor.')
        for device in result.get('gpu', {}).get('devices', []):
            for field in ('hotspot', 'memory_temperature', 'fan_rpm'):
                mapping = result['lhm'].get('mapped', {}).get('gpu.' + device['id'] + '.' + field)
                if mapping and mapping['unit'] == device['metrics'][field]['unit']:
                    device['metrics'][field] = mapping
        self.alerts.evaluate(result, p)
        result['active_alerts'] = self.alerts.active()
        temperatures = [d['metrics']['temperature'] for d in result.get('gpu', {}).get('devices', [])]
        gpu_missing = result.get('gpu', {}).get('status') != 'ok' or any(not fresh(r, time.time(), max(10, p.sample_interval * 3)) for r in temperatures)
        self.problem('GPU temperature', 'Fresh GPU temperature telemetry unavailable' if gpu_missing else '')
        self.gpu_missing_samples = self.gpu_missing_samples + 1 if gpu_missing else 0
        if self.gpu_missing_samples >= p.confirmation_samples:
            if not self.gpu_missing_reported and result['ts'] - self.gpu_missing_last_alert >= p.cooldown_seconds:
                self.emit('alert', 'GPU telemetry', 'warning',
                          'GPU core temperature monitoring unavailable; GPU safety cannot be established.',
                          dict(recovery=False))
                self.gpu_missing_last_alert = result['ts']
            self.gpu_missing_reported = True
        elif not gpu_missing and self.gpu_missing_reported:
            self.emit('alert', 'GPU telemetry', 'info', 'Fresh GPU telemetry recovered', dict(recovery=True))
            self.gpu_missing_reported = False
        for device in result.get('gpu', {}).get('devices', []):
            unavailable = [key for key, r in device['metrics'].items() if r['status'] == 'unavailable']
            self.problem(device['id'], 'Temporarily unavailable GPU sensors: ' + ', '.join(unavailable) if unavailable else '')
        self.persist(result)
        with self.errors_lock:
            result['errors'] = copy.deepcopy(self.errors)
        result['health'] = 'critical' if any(a['severity'] == 'critical' for a in result['active_alerts']) else 'warning' if result['active_alerts'] else 'degraded' if gpu_missing or result['errors'] else 'normal'
        result['database'] = dict(status=self.database_status, last_write=self.database_last_write)
        with self.lock:
            self.snapshot = result
        self.problem('Sampling loop', '')

    def persist(self, result):
        values = {}
        for component, fields in [('cpu', ('utilization', 'clock')), ('ram', ('used', 'percent', 'available', 'swap_used'))]:
            for field in fields:
                values[component + '.' + field] = result.get(component, {}).get(field)
        temp = result.get('cpu', {}).get('temperature')
        values['cpu.temperature'] = temp['value'] if fresh(temp, result['ts'], 30) else None
        for device in result.get('gpu', {}).get('devices', []):
            for name, reading in device['metrics'].items():
                values['gpu.' + device['id'] + '.' + name] = reading['value'] if fresh(reading, result['ts'], 30) else None
        for name in ('read_mib_s', 'write_mib_s'):
            values['storage.' + name] = result.get('storage', {}).get(name)
        try:
            self.store.insert(result['ts'], values)
            if time.monotonic() >= self.due.get('retention', 0):
                p = self.settings.preferences
                self.store.retain(p.full_retention_days, p.summary_retention_days)
                self.due['retention'] = time.monotonic() + 3600
            self.database_status = 'ok'
            self.database_last_write = result['ts']
            self.problem('SQLite', '')
        except Exception as error:
            self.database_status = 'error'
            self.problem('SQLite', 'Telemetry write failed: ' + type(error).__name__)

    def current(self):
        with self.lock:
            result = copy.deepcopy(self.snapshot)
        now = time.time()
        if result is None:
            return dict(status='starting', server_time=now, ts=None, errors={})
        p = self.settings.preferences
        age = now - result['ts']
        stale = age > max(10, p.sample_interval * 3)
        mark_stale(result.get('gpu', {}), now, max(10, p.sample_interval * 3))
        mark_stale(result.get('lhm', {}), now, 30)
        mark_stale(result.get('cpu', {}).get('temperature'), now, 30)
        result.update(server_time=now, age_seconds=age, sample_interval=p.sample_interval,
                      status='stale' if stale else 'degraded' if result['errors'] or result['database']['status'] != 'ok' else 'connected')
        return result
