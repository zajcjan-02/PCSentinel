"""Explicit, read-only hardware smoke test. Never invokes model inference.

Run with .venv/Scripts/python.exe -m tools.smoke_test from the project root.
Uses an isolated temporary account and database; type stop to end browser QA.
"""
import io
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone

import httpx
import psutil
import uvicorn

from app.auth import set_password
from app.config import ROOT, Settings
from app.main import create_app


def main():
    reports = ROOT / 'reports'
    reports.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='pc-sentinel-smoke-') as temporary:
        settings = Settings(temporary)
        settings.host = '0.0.0.0'
        settings.port = int(os.getenv('SMOKE_PORT', '8765'))
        settings.cookie_secure = False
        password = secrets.token_urlsafe(32)
        set_password(settings.auth_file, password)
        app = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port,
                                              access_log=False, log_level='warning', proxy_headers=False))
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{settings.port}'
        try:
            with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
                for _ in range(100):
                    if server.started and app.state.monitor.snapshot:
                        break
                    if not worker.is_alive():
                        raise RuntimeError('Smoke server could not start')
                    time.sleep(.1)
                assert client.get('/api/live').status_code == 401
                session = client.get('/api/session').json()
                result = client.post('/api/login', json={'password': password}, headers={'X-CSRF-Token': session['csrf']})
                result.raise_for_status()
                csrf = result.json()['csrf']
                assert client.post('/api/sensors/refresh').status_code == 403
                assert client.get('/').status_code == 200
                for _ in range(100):
                    live = client.get('/api/live').json()
                    if live.get('windows', {}).get('status') != 'pending':
                        break
                    time.sleep(.1)
                first = live['ts']
                cpu_start = psutil.Process().cpu_times()
                measure_start = time.monotonic()
                # No requests during this interval: sampling must continue independently.
                time.sleep(6)
                live = client.get('/api/live').json()
                assert live['ts'] > first
                history = client.get('/api/history?seconds=300').json()
                assert len(history['points']) >= 2
                assert any(any(k.startswith('gpu.') for k in point['values']) for point in history['points'])
                response = client.get('/api/export?seconds=300')
                response.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                    assert archive.testzip() is None
                    assert b'epoch_seconds' in archive.read('telemetry.csv')
                    assert password.encode() not in b''.join(archive.read(n) for n in archive.namelist())
                (reports / 'actual-hardware-diagnostics.zip').write_bytes(response.content)
                gpu = live['gpu']['devices'][0]
                m = gpu['metrics']
                assert m['temperature']['status'] == 'ok'
                assert 0 <= m['temperature']['value'] < 120
                assert 0 <= m['utilization']['value'] <= 100
                assert 0 <= m['vram_used']['value'] <= m['vram_total']['value']
                assert live['ram']['total'] > 0
                addresses = socket.gethostbyname_ex(socket.gethostname())[2]
                lan_checks = {}
                for address in addresses:
                    if not address.startswith('127.'):
                        try:
                            lan_checks[address] = client.get(f'http://{address}:{settings.port}/health').status_code == 200
                        except httpx.HTTPError:
                            lan_checks[address] = False
                cpu_end = psutil.Process().cpu_times()
                report = dict(verified_utc=datetime.now(timezone.utc).isoformat(), python=sys.version,
                    identity=live['identity'], gpu_name=gpu['name'], gpu_metrics=m, ram=live['ram'],
                    storage=live['storage'], physical_disks=live.get('physical_disks'),
                    windows_event_count=len(live.get('windows', {}).get('events', [])),
                    windows_sources=sorted({e['source'] for e in live.get('windows', {}).get('events', [])}),
                    optional_provider_status={key:live.get(key, {}).get('status') for key in ('lhm','ollama','windows')},
                    authentication=True, csrf=True, export_zip_crc=True, history_points=len(history['points']),
                    independent_sampling=True, database_status=live['database'], lan_binding=lan_checks,
                    ipad_tested=False, cpu_seconds_during_idle_sampling=(cpu_end.user+cpu_end.system)-(cpu_start.user+cpu_start.system),
                    measurement_seconds=time.monotonic()-measure_start, working_set_mib=psutil.Process().memory_info().rss/2**20,
                    limitations=['Temporary isolated smoke account/database. No production password was set.',
                                 'No real inference, GPU stress, fan/driver controls, firewall changes or router changes.'])
                (reports / 'smoke-results.json').write_text(json.dumps(report, indent=2), 'utf-8')
                # The orchestrator retains this temporary session in memory for browser QA.
                print(json.dumps(dict(browser_cookie=client.cookies.get('sentinel_session'), csrf=csrf,
                                      url=base, report='reports/smoke-results.json')), flush=True)
                for line in sys.stdin:
                    if line.strip() == 'stop':
                        break
        finally:
            server.should_exit = True
            worker.join(timeout=50)


if __name__ == '__main__':
    main()
