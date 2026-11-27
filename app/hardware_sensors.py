import re
import time

from .metrics import metric


def parse_sensors(tree):
    sensors = []

    def visit(node, parents):
        name = str(node.get('Text', ''))
        path = parents + [name]
        identifier = node.get('SensorId') or node.get('sensorid')
        if identifier:
            raw = str(node.get('Value', ''))
            match = re.match(r'^\s*(-?\d+(?:[.,]\d+)?)\s*(.*?)\s*$', raw)
            unit = match[2] if match else ''
            value = float(match[1].replace(',', '.')) if match else None
            sensors.append(dict(id=identifier, name=name, path=' / '.join(path),
                                type=str(node.get('Type', '')), **metric(value, unit)))
        for child in node.get('Children', []):
            visit(child, path)

    visit(tree, [])
    # Stable SensorId avoids duplicates if the tree lists a sensor more than once.
    return list({s['id']: s for s in sensors}.values())


class HardwareSensors:
    def __init__(self, client):
        self.client = client

    def collect(self, preferences):
        if not preferences.lhm_enabled:
            return dict(status='disabled', detail='Connect LibreHardwareMonitor to enable additional sensors.', sensors=[], mapped={})
        try:
            response = self.client.get(preferences.lhm_url + '/data.json', timeout=2)
            response.raise_for_status()
            sensors = parse_sensors(response.json())
            lookup = {sensor['id']: sensor for sensor in sensors}
            mapped = {}
            for key, identifier in preferences.sensor_mappings.items():
                mapped[key] = lookup.get(identifier, metric(status='unavailable', detail='Mapped sensor not exposed by provider'))
            # Only unambiguous, explicitly named package sensors are auto-selected.
            for key, names, hardware, unit in [
                ('cpu_package', {'cpu package', 'cpu (tctl/tdie)'}, 'cpu', '°C'),
                ('cpu_power', {'cpu package', 'package'}, 'cpu', 'W'),
            ]:
                if key in mapped:
                    continue
                matches = [s for s in sensors if s['name'].lower() in names and hardware in s['id'].lower()
                           and s['unit'].replace(' ', '') == unit]
                if len(matches) == 1:
                    mapped[key] = matches[0]
            return dict(status='ok', sensors=sensors, mapped=mapped, at=time.time())
        except Exception as error:
            return dict(status='unavailable', detail='LibreHardwareMonitor is not reachable or returned invalid sensor data (' + type(error).__name__ + ').', sensors=[], mapped={})
