import argparse
import getpass
import json
import os
import subprocess

import psutil

from .auth import set_password
from .config import ROOT, Settings
from .storage import Store


def protect(path):
    if os.name == 'nt':
        user = os.environ.get('USERDOMAIN', '') + '\\' + os.environ['USERNAME']
        result = subprocess.run(['icacls.exe', str(path), '/inheritance:r', '/grant:r',
                                 user + ':(OI)(CI)F' if path.is_dir() else user + ':F',
                                 '*S-1-5-18:(OI)(CI)F' if path.is_dir() else '*S-1-5-18:F'],
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            print('File permissions could not be narrowed automatically; keep this folder private.')


def main():
    parser = argparse.ArgumentParser(description='Local PC Sentinel setup; passwords are never command arguments.')
    parser.add_argument('--password', action='store_true', help='Prompt securely for a new administrator password')
    parser.add_argument('--show', action='store_true')
    args = parser.parse_args()
    settings = Settings()
    if args.show:
        print(json.dumps(dict(host=settings.host, port=settings.port, configured=settings.auth_file.exists(),
                              python_executable=psutil.Process().exe())))
        return
    if args.password or not settings.auth_file.exists():
        password = getpass.getpass('New PC Sentinel administrator password (12+ characters): ')
        if password != getpass.getpass('Confirm password: '):
            raise SystemExit('Passwords do not match.')
        set_password(settings.auth_file, password)
        with Store(settings.data_dir / 'sentinel.sqlite3').connect() as db:
            db.execute('DELETE FROM sessions')
        print('Administrator password saved as a salted scrypt hash. Existing sessions revoked.')
    protect(settings.data_dir)
    if settings.auth_file.exists():
        protect(settings.auth_file)
    if (ROOT / '.env').exists():
        protect(ROOT / '.env')


if __name__ == '__main__':
    main()
