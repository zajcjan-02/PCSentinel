import time

import pynvml as nvml

from .metrics import metric


def text(value):
    return value.decode(errors='replace') if isinstance(value, bytes) else str(value)


class GPU:
    def __init__(self, backend=None):
        self.n = backend or nvml
        self.initialized = False
        self.devices = []
        self.unsupported = set()
        self.retry_at = 0
        self.error = ''
        self.process_at = 0
        self.process_cache = {}

    def initialize(self):
        try:
            if not self.initialized:
                self.n.nvmlInit()
                self.initialized = True
            devices = []
            for index in range(self.n.nvmlDeviceGetCount()):
                handle = self.n.nvmlDeviceGetHandleByIndex(index)
                devices.append(dict(handle=handle, id=text(self.n.nvmlDeviceGetUUID(handle)),
                                    name=text(self.n.nvmlDeviceGetName(handle))))
            self.devices = sorted(devices, key=lambda d: ('5090' not in d['name'], d['name']))
            self.error = ''
            return True
        except Exception as error:
            self.error = type(error).__name__
            self.close()
            self.retry_at = time.monotonic() + 30
            return False

    def close(self):
        if self.initialized:
            try:
                self.n.nvmlShutdown()
            except Exception:
                pass
        self.initialized = False

    def refresh(self):
        self.close()
        self.unsupported.clear()
        self.retry_at = 0
        self.process_at = 0

    def query(self, device, key, unit, function):
        cache_key = (device['id'], key)
        if cache_key in self.unsupported:
            return metric(unit=unit, status='unsupported', detail='Not supported by this driver/device')
        try:
            return metric(function(), unit)
        except (AttributeError, self.n.NVMLError_NotSupported, self.n.NVMLError_FunctionNotFound):
            self.unsupported.add(cache_key)
            return metric(unit=unit, status='unsupported', detail='Not supported by this driver/device')
        except Exception as error:
            if isinstance(error, (self.n.NVMLError_Uninitialized, self.n.NVMLError_GpuIsLost, self.n.NVMLError_DriverNotLoaded)):
                self.error = type(error).__name__
            return metric(unit=unit, status='unavailable', detail=type(error).__name__)

    def collect(self):
        if not self.initialized:
            if time.monotonic() < self.retry_at or not self.initialize():
                return dict(status='backend_failure', detail=self.error, devices=[])
        devices = []
        get_processes = time.monotonic() >= self.process_at
        for device in self.devices:
            n, handle = self.n, device['handle']
            result = dict(id=device['id'], name=device['name'], metrics={})
            m = result['metrics']
            q = lambda key, unit, function: self.query(device, key, unit, function)
            m['temperature'] = q('temperature', '°C', lambda: n.nvmlDeviceGetTemperature(handle, n.NVML_TEMPERATURE_GPU))
            m['utilization'] = q('utilization', '%', lambda: n.nvmlDeviceGetUtilizationRates(handle).gpu)
            # Capacity occupancy is separate from the NVML memory controller busy percentage.
            m['memory_controller'] = q('memory_controller', '%', lambda: n.nvmlDeviceGetUtilizationRates(handle).memory)
            memory = q('memory', 'GiB', lambda: n.nvmlDeviceGetMemoryInfo(handle))
            for key in ('used', 'total'):
                m['vram_' + key] = metric(getattr(memory['value'], key) / 2**30, 'GiB') if memory['status'] == 'ok' else dict(memory)
            m['vram_percent'] = metric(m['vram_used']['value'] / m['vram_total']['value'] * 100, '%') if memory['status'] == 'ok' and m['vram_total']['value'] else metric(unit='%', status=memory['status'])
            m['power'] = q('power', 'W', lambda: n.nvmlDeviceGetPowerUsage(handle) / 1000)
            m['power_limit'] = q('power_limit', 'W', lambda: n.nvmlDeviceGetPowerManagementLimit(handle) / 1000)
            m['clock'] = q('clock', 'MHz', lambda: n.nvmlDeviceGetClockInfo(handle, n.NVML_CLOCK_GRAPHICS))
            m['memory_clock'] = q('memory_clock', 'MHz', lambda: n.nvmlDeviceGetClockInfo(handle, n.NVML_CLOCK_MEM))
            m['fan'] = q('fan', '%', lambda: n.nvmlDeviceGetFanSpeed(handle))
            m['pstate'] = q('pstate', '', lambda: 'P' + str(n.nvmlDeviceGetPerformanceState(handle)))
            m['throttle_mask'] = q('throttle_mask', '', lambda: n.nvmlDeviceGetCurrentClocksEventReasons(handle))
            if m['throttle_mask']['status'] == 'unsupported':
                m['throttle_mask'] = q('legacy_throttle', '', lambda: n.nvmlDeviceGetCurrentClocksThrottleReasons(handle))
            flags = [('gpu_idle', 'Idle'), ('applications_clocks_setting', 'Application clocks'),
                     ('sw_power_cap', 'Power cap'), ('hw_slowdown', 'Hardware slowdown'),
                     ('sync_boost', 'Sync boost'), ('sw_thermal_slowdown', 'Software thermal slowdown'),
                     ('hw_thermal_slowdown', 'Hardware thermal slowdown'), ('hw_power_brake_slowdown', 'Power brake'),
                     ('display_clock_setting', 'Display clocks')]
            mask = m['throttle_mask']['value']
            result['clock_reasons'] = [label for flag, label in flags if mask is not None and mask & getattr(n, 'nvmlClocksEventReason_' + flag, getattr(n, 'nvmlClocksThrottleReason_' + flag, 0))]
            for key, function in [('encoder', 'nvmlDeviceGetEncoderUtilization'), ('decoder', 'nvmlDeviceGetDecoderUtilization')]:
                m[key] = q(key, '%', lambda function=function: getattr(n, function)(handle)[0])
            m['fan_rpm'] = q('fan_rpm', 'RPM', lambda: n.nvmlDeviceGetFanSpeedRPM(handle))
            # Consumer NVML does not provide a documented universal hotspot sensor.
            m['hotspot'] = metric(unit='°C', status='unsupported', detail='Map an identified LibreHardwareMonitor sensor if exposed')
            m['memory_temperature'] = q('memory_temperature', '°C', lambda: self.memory_temperature(handle))
            if get_processes:
                process = q('processes', '', lambda: [dict(pid=p.pid,
                    vram_gib=p.usedGpuMemory / 2**30 if isinstance(p.usedGpuMemory, int) and 0 <= p.usedGpuMemory < 2**60 else None)
                    for p in n.nvmlDeviceGetComputeRunningProcesses(handle)])
                self.process_cache[device['id']] = process
            result['processes'] = self.process_cache.get(device['id'], metric(status='unavailable'))
            devices.append(result)
        if get_processes:
            self.process_at = time.monotonic() + 10
        if self.error:
            self.close()
            self.retry_at = time.monotonic() + 30
            return dict(status='backend_failure', detail=self.error, devices=devices)
        return dict(status='ok' if devices else 'unavailable', detail='' if devices else 'No NVIDIA GPUs detected', devices=devices)

    def memory_temperature(self, handle):
        n = self.n
        field = getattr(n, 'NVML_FI_DEV_MEMORY_TEMP')
        reading = n.nvmlDeviceGetFieldValues(handle, [field])[0]
        if reading.nvmlReturn != n.NVML_SUCCESS:
            raise n.NVMLError(reading.nvmlReturn)
        names = {n.NVML_VALUE_TYPE_UNSIGNED_INT: 'uiVal', n.NVML_VALUE_TYPE_UNSIGNED_LONG: 'ulVal',
                 n.NVML_VALUE_TYPE_UNSIGNED_LONG_LONG: 'ullVal', n.NVML_VALUE_TYPE_SIGNED_LONG_LONG: 'sllVal',
                 n.NVML_VALUE_TYPE_DOUBLE: 'dVal'}
        return getattr(reading.value, names[reading.valueType])
