"""Run the isolated regression suite with external networking disabled."""
import ipaddress
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch


def allowed(host):
    if host in ('localhost', b'localhost', None):
        return True
    try:
        return ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host).is_loopback
    except ValueError:
        return False


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root))
    os.environ['AI_GROUP_SKIP_ENV'] = '1'
    os.environ['RUN_MYSQL_CONCURRENCY'] = '0'
    connect, connect_ex, resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def guard(operation):
        def wrapped(sock, address, *args, **kwargs):
            if isinstance(address, tuple) and not allowed(address[0]):
                raise AssertionError('Offline test blocked an external socket')
            return operation(sock, address, *args, **kwargs)
        return wrapped

    def guarded_resolve(host, *args, **kwargs):
        if not allowed(host):
            raise AssertionError('Offline test blocked external DNS resolution')
        return resolve(host, *args, **kwargs)

    with patch.object(socket.socket, 'connect', guard(connect)), \
         patch.object(socket.socket, 'connect_ex', guard(connect_ex)), \
         patch.object(socket, 'getaddrinfo', guarded_resolve):
        suite = unittest.TestSuite(unittest.defaultTestLoader.discover(str(root / 'tests'), pattern=pattern)
                                   for pattern in (sys.argv[1:] or ['test_*.py']))
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
