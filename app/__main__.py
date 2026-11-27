import socket

import uvicorn

from .config import Settings
from .main import create_app


if __name__ == '__main__':
    settings = Settings()
    print(f'PC SENTINEL · http://127.0.0.1:{settings.port}')
    if settings.host in {'0.0.0.0', '::'}:
        try:
            for address in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not address.startswith('127.'):
                    print(f'LAN: http://{address}:{settings.port}')
        except OSError:
            print('LAN: use the IPv4 address shown by ipconfig.')
    if not settings.auth_file.exists():
        raise SystemExit('Administrator password missing. Run .\\setup.ps1 to configure it, then .\\start.ps1.')
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, workers=1,
                reload=False, proxy_headers=False, server_header=False, access_log=False)
