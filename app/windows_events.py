import json
import os
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime


def powershell(script, timeout=15):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run(['powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            timeout=timeout, creationflags=flags)
    if result.returncode:
        raise RuntimeError('Windows query unavailable (permissions or provider); exit ' + str(result.returncode))
    return result.stdout.strip().lstrip('\ufeff')


NS = {'e': 'http://schemas.microsoft.com/win/2004/08/events/event'}


def parse_events(xml):
    root = ET.fromstring(xml)
    items = []
    for event in root.findall('e:Event', NS):
        system = event.find('e:System', NS)
        source = system.find('e:Provider', NS).get('Name', '')
        event_id = int(system.findtext('e:EventID', '0', NS))
        level = int(system.findtext('e:Level', '0', NS))
        timestamp = system.find('e:TimeCreated', NS).get('SystemTime')
        ts = datetime.fromisoformat(timestamp.replace('Z', '+00:00')).timestamp()
        description = event.findtext('e:RenderingInfo/e:Message', '', NS)
        if not description:
            data = event.findall('e:EventData/e:Data', NS)
            description = '; '.join((d.get('Name', '') + ': ' + (d.text or '')).strip(': ') for d in data)[:1500]
        hints = {41: 'Unexpected shutdown recorded; this does not identify a power supply fault.',
                 4101: 'Display driver recovery recorded; this does not establish overheating.',
                 6008: 'Previous shutdown was unexpected.'}
        items.append(dict(ts=ts, source=source, event_id=event_id,
                          record_id=system.findtext('e:EventRecordID', '', NS),
                          severity={1: 'critical', 2: 'critical', 3: 'warning', 4: 'info', 5: 'info'}.get(level, 'info'),
                          message=(description or f'{source} event {event_id}')[:1800], interpretation=hints.get(event_id, 'Event evidence; inspect Windows Event Viewer for full context.')))
    return items


def collect_events():
    if os.name != 'nt':
        return dict(status='unsupported', detail='Windows Event Logs require Windows', events=[])
    query = "*[System[TimeCreated[timediff(@SystemTime) <= 86400000] and (Provider[@Name='Display'] or Provider[@Name='nvlddmkm'] or Provider[@Name='Microsoft-Windows-WHEA-Logger'] or (Provider[@Name='Microsoft-Windows-Kernel-Power'] and EventID=41) or EventID=6008)]]"
    try:
        result = subprocess.run(['wevtutil.exe', 'qe', 'System', '/q:' + query, '/f:RenderedXml', '/rd:true', '/c:100', '/e:Events'],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise RuntimeError('Event Log access denied or query failed')
        return dict(status='ok', events=parse_events(result.stdout) if result.stdout.strip() else [])
    except Exception as error:
        return dict(status='unavailable', detail=str(error)[:200], events=[])


def physical_disks():
    if os.name != 'nt':
        return dict(status='unsupported', disks=[])
    script = '''[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); $ErrorActionPreference='Stop';
    @(Get-PhysicalDisk | ForEach-Object {
        $disk = $_; $r = $null; try { $r = $disk | Get-StorageReliabilityCounter -ErrorAction Stop } catch {}
        [pscustomobject]@{name=$disk.FriendlyName; id=$disk.DeviceId; media_type=[string]$disk.MediaType;
        bus=[string]$disk.BusType; size_gib=($disk.Size / 1GB); health=[string]$disk.HealthStatus;
        operational=($disk.OperationalStatus -join ','); temperature=$r.Temperature;
        read_errors=$r.ReadErrorsUncorrected; write_errors=$r.WriteErrorsUncorrected; wear=$r.Wear}
    }) | ConvertTo-Json -Compress -Depth 3'''
    try:
        data = json.loads(powershell(script) or '[]')
        disks = data if isinstance(data, list) else [data]
        for disk in disks:
            if disk.get('temperature') == 0:
                disk['temperature'] = None
        return dict(status='ok', disks=disks)
    except Exception as error:
        return dict(status='unavailable', detail=str(error), disks=[])
