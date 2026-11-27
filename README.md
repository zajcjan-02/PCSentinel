# PC Sentinel

PC Sentinel is a self-hosted Windows hardware monitor. It records live telemetry and system events so you can watch a PC from another device on your local network or review what happened before a slowdown, driver recovery, or unexpected shutdown. The sampler keeps running when the dashboard is closed.

## What it monitors

| Provider | Measurements |
| --- | --- |
| NVIDIA NVML via `nvidia-ml-py` | Per-GPU core temperature, utilization, dedicated VRAM capacity and usage, memory controller activity, power and power limit, graphics and memory clocks, fan speed, performance state, clock event flags, video engine utilization, and compute process IDs where available |
| Python `psutil` and Windows APIs | CPU utilization by logical processor, CPU identity and clock, process count and top CPU processes, RAM and pagefile use, logical drive capacity, and combined disk throughput |
| Windows System event log | Recent display driver, WHEA, and unexpected shutdown events |
| Windows Storage cmdlets | Physical disk inventory and health, with temperature and reliability counters where available |
| LibreHardwareMonitor (optional) | CPU package temperature and additional GPU, motherboard, cooling, voltage, and power readings when the provider exposes them |
| Ollama (optional) | Loaded models and their reported VRAM usage using the local read-only `GET /api/ps` endpoint |

The browser dashboard has Overview, History, Events, and Settings views, a GPU selector, interactive Canvas charts, and diagnostic ZIP export. It displays fresh, stale, unavailable, and unsupported readings and keeps the last successful sample timestamp visible when the connection drops. Temperature alerts use consecutive samples, hysteresis, and a cooldown. Browser notifications depend on client support, permission, and a secure context.

## Architecture

```mermaid
flowchart LR
    Hardware["NVML, psutil, Windows APIs"] --> Sampler["Telemetry sampler"]
    Optional["Windows queries and localhost providers"] --> Worker["Provider polling thread"]
    Worker --> Sampler
    Sampler --> Snapshot["In-memory live snapshot"]
    Sampler --> Store[("SQLite samples, summaries, events")]
    Snapshot --> API["FastAPI on Uvicorn"]
    Store <--> API
    API <--> Browser["HTML, CSS, JavaScript and Canvas dashboard"]
```

One Uvicorn process serves the static dashboard and JSON API. A background thread samples hardware every two seconds by default. A second thread polls LibreHardwareMonitor and Ollama every ten seconds, Windows events every minute, and physical disks every five minutes. The sampler maintains one in-memory snapshot and commits numeric readings and minute summaries to SQLite in a single transaction. History returns bounded batches with means and min/max values. The application uses SQLite WAL mode and rotates its monitoring log at 2 MB with three backups.

## Requirements

- Windows 11 with PowerShell and the Windows Python launcher. The provided setup script creates a Python 3.12 virtual environment. An existing Python 3.11+ virtual environment at `.venv` can also be used.
- An NVIDIA GPU and driver exposing NVML for GPU telemetry. CPU, RAM, storage, and other available providers continue when NVML is unavailable. Sensor coverage depends on the device, driver, and permissions.
- A modern browser with JavaScript and Canvas support. The frontend uses local assets and has no build step.
- Only if needed, a local LibreHardwareMonitor instance for additional sensors or a local Ollama instance for loaded-model status. Both services are installed and started separately.

## Install and run

From the project root in PowerShell:

```powershell
.\setup.ps1
.\start.ps1
```

Setup installs `requirements.txt` in `.venv`, creates `.env` from the example if needed, and prompts for an administrator password of at least 12 characters. It saves a salted scrypt hash in `data/admin.json` and attempts to restrict Windows permissions on the account, data directory, and environment file to the current user and SYSTEM. The requirements file includes the offline test runner. `requirements-lock.txt` records the pinned Windows dependency set for reproducible installs.

If your PowerShell execution policy blocks the scripts, use a process-scoped override:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

Open `http://127.0.0.1:8765` and sign in. Leave the PowerShell window open and press Ctrl+C for a normal shutdown. Startup checks for an existing listener, and a data-directory lock prevents two samplers sharing a data directory. Run one worker with reload disabled.

Use `.\setup.ps1 -SetPassword` to reset the password and revoke active sessions. Use `.\setup.ps1 -AutoStart` to register an optional limited-privilege Task Scheduler entry that starts the monitor at the current user's sign-in. The task is named **PC Sentinel**.

### Access from another device

With the default bind of `0.0.0.0`, the monitor listens on local IPv4 interfaces. Find the PC's active Wi-Fi or Ethernet IPv4 address using `ipconfig` or the LAN URLs printed at startup. Open `http://<PC-LAN-IP>:8765` from a device on the same trusted network. Substitute your configured port if you changed it.

If Windows Firewall blocks access, run `.\setup.ps1 -Firewall` from elevated PowerShell to create a rule for the configured port and Python executable on Private networks, restricted to `LocalSubnet`. Guest networks can isolate clients. Update the rule if you change the port or Python installation.

### Configuration

The app loads `.env` from the project root. Existing environment variables take precedence over that file. Preference defaults come from the environment until the Settings page saves `data/settings.json`. After that, the saved preferences take precedence. Bind, allowed hosts, cookie security, and the data directory are startup settings.

| Setting | Default and purpose |
| --- | --- |
| `MONITOR_HOST`, `MONITOR_PORT` | `0.0.0.0`, `8765`. Set the host to `127.0.0.1` for local-only access. |
| `MONITOR_ALLOWED_HOSTS` | Optional comma-separated additional trusted hostnames or addresses. Loopback, the machine hostname, and detected host addresses are already accepted. |
| `SENTINEL_DATA_DIR` | Optional path to the runtime data directory. The default is `data/` under the project root. Use an absolute path for a custom directory if launching from different working directories. |
| `COOKIE_SECURE` | `false` for plain HTTP. Set to `true` when serving HTTPS. |
| `SAMPLE_INTERVAL` | `2` seconds. The Settings page accepts 1–60 seconds. |
| `FULL_RETENTION_DAYS`, `SUMMARY_RETENTION_DAYS` | `7` days of full-resolution samples and `30` days of minute summaries and events. |
| `LHM_ENABLED`, `LHM_URL` | `false`, `http://127.0.0.1:8085`. Enable the local sensor provider and set its base URL. |
| `OLLAMA_ENABLED`, `OLLAMA_URL` | `true`, `http://127.0.0.1:11434`. Disable in Settings if Ollama is absent and you do not want its availability reported. |

The dashboard also exposes GPU and CPU warning/critical thresholds, confirmation samples, recovery hysteresis, cooldown, and sensor mappings. For LibreHardwareMonitor, enable its local web server and use a loopback base URL. Open **Settings**, enable the provider, save, and choose **Rediscover sensors**. Use the discovered stable sensor IDs and check their names and units before saving mappings. An unambiguous CPU package or CPU (Tctl/Tdie) temperature may be selected automatically. CCD readings remain separate. Ollama and LibreHardwareMonitor both accept loopback HTTP(S) base URLs only.

## HTTP endpoints

| Method and path | Purpose |
| --- | --- |
| `GET /`, `GET /static/…` | Dashboard HTML, JavaScript, and CSS |
| `GET /health` | Process responsiveness |
| `GET /api/session` | Session state and CSRF token |
| `POST /api/login`, `POST /api/logout` | Sign-in and sign-out |
| `GET /api/live` | Current readings, provider status, alerts, and heartbeat |
| `GET /api/history` | History with optional `seconds`, `end` (UTC epoch seconds), and `points` |
| `GET /api/events` | Event list with optional `kind`, `seconds`, and `limit` |
| `GET /api/settings`, `POST /api/settings` | Read and save monitoring preferences |
| `POST /api/sensors/refresh` | Request sensor rediscovery and NVML reinitialization |
| `GET /api/export` | Diagnostic ZIP for the requested `seconds`, up to 24 hours |

The monitoring, settings, and export endpoints require a signed-in session. POST requests require the session's `X-CSRF-Token`. Login starts with the anonymous session from `GET /api/session` and returns a rotated token on success. The export contains a manifest, full-resolution telemetry CSV, aggregated history JSON, the current hardware snapshot, and event data.

## Network and data security

The default listener is reachable on any local interface where the firewall permits it. Use a trusted LAN or bind to loopback. Plain HTTP exposes credentials, cookies, and telemetry to observers on the network. Keep the service off the public internet and avoid router port forwarding.

For HTTPS, obtain a certificate trusted by your clients and matching the name or address they use. Set `COOKIE_SECURE=true` in `.env`, then launch Uvicorn with TLS from the project root. Adjust the host, port, and certificate paths for your installation.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8765 --workers 1 --ssl-certfile .\sentinel.pem --ssl-keyfile .\sentinel.key --no-proxy-headers --no-access-log
```

Keep the runtime data directory, environment file, certificate private key, and exports private. Diagnostic exports can include host, process, drive, and sensor identifiers and Windows event content. Review an export before sharing it.

## Limitations and troubleshooting

- **No GPU readings.** Check the NVIDIA driver and GPU, then select **Rediscover sensors**. Unsupported metrics depend on hardware and driver capabilities. NVML retries an unavailable backend after a backoff. Windows driver models may expose compute process IDs without per-process VRAM.
- **Missing CPU temperature or cooling readings.** Check the LibreHardwareMonitor listener, verify the unit and mapping, and confirm that the provider can read the sensor with its current Windows permissions. Some physical disk reliability counters may also need higher permissions.
- **Dashboard will not connect.** Check the port, bind address, allowed host, firewall profile, and the active network interface. If TLS is enabled, use the correct HTTPS URL and a trusted certificate. The startup script reports port conflicts.
- **History stops updating.** Check free space, write permissions, and `data/sentinel.log`. The live sampler reports database failures separately. SQLite can retain allocated disk space for reuse after expiry.
- **A freeze or shutdown interrupted recording.** Review samples committed before the interruption and the Windows events after restart. The monitor needs a running host. Hardware events provide evidence, but a display reset or unexpected shutdown alone cannot establish a thermal or power-supply diagnosis.

## Project layout and verification

```text
app/
  __main__.py, main.py, setup.py    Launcher, HTTP app, local setup
  config.py, auth.py               Preferences and administrator sessions
  monitoring.py, alerts.py         Sampling, provider polling, alert evaluation
  gpu.py, system.py, disks.py      Primary hardware collectors
  hardware_sensors.py, ollama.py   Optional localhost providers
  windows_events.py, metrics.py    Windows queries and metric status handling
  storage.py                      SQLite samples, summaries, and events
  static/                         Dashboard HTML, CSS, and JavaScript
tests/                            Offline hardware, storage, and API tests
tools/smoke_test.py                Live Windows/NVML smoke test
setup.ps1, start.ps1               Windows entry points
.env.example                      Local configuration defaults
requirements*.txt                 Python dependencies and pinned versions
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
```

On a Windows host with working NVIDIA telemetry, run `.\.venv\Scripts\python.exe -m tools.smoke_test` with port 8765 free, or set `SMOKE_PORT` to a free port. The smoke test uses a temporary account and database, writes local diagnostic artifacts to `reports/`, and waits for `stop` or end-of-input before closing.
