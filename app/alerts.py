import time

from .metrics import fresh


class Alerts:
    def __init__(self, emit):
        self.emit = emit
        self.states = {}

    def check(self, key, component, value, warning, critical, preferences, now=None):
        now = time.time() if now is None else now
        state = self.states.setdefault(key, dict(level=0, pending=0, count=0, last=-1e20, highest=0, missing=0))
        if value is None:
            state['count'] = 0
            state['missing'] += 1
            # Missing temperature never clears an existing thermal warning.
            return
        state['missing'] = 0
        target = 2 if value >= critical else 1 if value >= warning else 0
        if state['level'] == 2 and value > critical - preferences.hysteresis:
            target = 2
        elif state['level'] >= 1 and target == 0 and value > warning - preferences.hysteresis:
            target = 1
        if target == state['level']:
            state['count'] = 0
            return
        state['count'] = state['count'] + 1 if state['pending'] == target else 1
        state['pending'] = target
        if state['count'] < preferences.confirmation_samples:
            return
        previous = state['level']
        state.update(level=target, count=0)
        if target == 0 or target > state['highest'] or now - state['last'] >= preferences.cooldown_seconds:
            threshold = critical if target == 2 else warning
            self.emit('alert', component, 'critical' if target == 2 else 'warning' if target == 1 else 'info',
                      'Temperature recovered' if target == 0 else f'Temperature sustained above {threshold:g} °C',
                      dict(key=key, value=value, unit='°C', threshold=threshold, recovery=target == 0), ts=now)
            if target:
                state['last'] = now
                state['highest'] = target

    def evaluate(self, snapshot, preferences):
        now = snapshot['ts']
        for gpu in snapshot.get('gpu', {}).get('devices', []):
            reading = gpu['metrics']['temperature']
            self.check('gpu.' + gpu['id'], gpu['name'], reading['value'] if fresh(reading, now) else None,
                       preferences.gpu_warning, preferences.gpu_critical, preferences, now)
        cpu = snapshot.get('cpu', {}).get('temperature')
        self.check('cpu', 'CPU', cpu['value'] if fresh(cpu, now) else None,
                   preferences.cpu_warning, preferences.cpu_critical, preferences, now)

    def active(self):
        return [dict(key=key, severity='critical' if state['level'] == 2 else 'warning',
                     condition='Temperature above threshold', measurement_unavailable=state['missing'] > 0)
                for key, state in self.states.items() if state['level']]
