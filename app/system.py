import os
import platform
import socket
import time

import psutil


def cpu_model():
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
                return winreg.QueryValueEx(key, 'ProcessorNameString')[0].strip()
        except OSError:
            pass
    return platform.processor() or 'Unknown CPU'


class System:
    def __init__(self):
        self.identity = dict(hostname=socket.gethostname(), cpu_model=cpu_model(), os=platform.platform(),
                             physical_cores=psutil.cpu_count(logical=False), logical_cores=psutil.cpu_count(),
                             boot_time=psutil.boot_time())
        self.process_at = 0
        self.top = []
        self.process_count = 0
        self.tracked = {}
        psutil.cpu_percent(percpu=True)

    def collect(self):
        cores = psutil.cpu_percent(percpu=True)
        frequency = psutil.cpu_freq()
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        if time.monotonic() >= self.process_at:
            processes = []
            current = {}
            for process in psutil.process_iter(['pid', 'name']):
                try:
                    # Keep Process instances between scans so cpu_percent measures an interval.
                    previous = self.tracked.get(process.pid, process)
                    current[process.pid] = previous
                    percent = previous.cpu_percent() / (psutil.cpu_count() or 1)
                    if process.pid != 0:
                        processes.append(dict(pid=process.pid, name=process.info['name'], cpu_percent=round(percent, 1)))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            self.tracked = current
            self.process_count = len(current)
            self.top = sorted(processes, key=lambda p: p['cpu_percent'], reverse=True)[:8]
            self.process_at = time.monotonic() + 10
        return dict(identity=self.identity, uptime_seconds=time.time() - self.identity['boot_time'],
                    cpu=dict(utilization=round(sum(cores) / max(1, len(cores)), 1), cores=cores,
                             clock=frequency.current if frequency else None, process_count=self.process_count,
                             top_processes=self.top),
                    ram=dict(total=memory.total / 2**30, used=memory.used / 2**30,
                             available=memory.available / 2**30, percent=memory.percent,
                             swap_total=swap.total / 2**30, swap_used=swap.used / 2**30, swap_percent=swap.percent,
                             pressure='High' if memory.available / max(1, memory.total) < .1 else 'Normal', unit='GiB'))
