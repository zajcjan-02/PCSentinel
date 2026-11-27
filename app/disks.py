import ctypes
import os
import time

import psutil


def drive_name(mountpoint):
    if os.name != 'nt':
        return ''
    label = ctypes.create_unicode_buffer(261)
    if ctypes.windll.kernel32.GetVolumeInformationW(str(mountpoint), label, len(label), None, None, None, None, 0):
        return label.value
    return ''


class Disks:
    def __init__(self):
        self.capacity_at = 0
        self.drives = []
        self.previous = None

    def collect(self):
        now = time.monotonic()
        if now >= self.capacity_at:
            drives = []
            for partition in psutil.disk_partitions(all=False):
                if 'cdrom' in partition.opts or not partition.fstype:
                    continue
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                    drives.append(dict(drive=partition.device, mountpoint=partition.mountpoint,
                                       name=drive_name(partition.mountpoint), filesystem=partition.fstype,
                                       total=usage.total / 2**30, used=usage.used / 2**30,
                                       free=usage.free / 2**30, percent=usage.percent, unit='GiB'))
                except (OSError, PermissionError):
                    continue
            self.drives = drives
            self.capacity_at = now + 60
        counters = psutil.disk_io_counters()
        read = write = None
        if counters and self.previous:
            at, old = self.previous
            read = max(0, counters.read_bytes - old.read_bytes) / max(.001, now - at) / 2**20
            write = max(0, counters.write_bytes - old.write_bytes) / max(.001, now - at) / 2**20
        if counters:
            self.previous = (now, counters)
        return dict(drives=self.drives, read_mib_s=read, write_mib_s=write, throughput_scope='All physical disks combined')
