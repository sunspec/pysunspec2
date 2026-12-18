"""Check what insecure_skip_tls_verify turns off."""
import contextlib
import os
import socket
import ssl
import threading

import pytest

from sunspec2.modbus.modbus import ModbusClientError, ModbusClientTCP

TLS_DATA = os.path.join(os.path.dirname(__file__), 'tls_data')
# A server certificate issued by a CA that is not in the client's CA file.
FOREIGN_CERTFILE = os.path.join(TLS_DATA, 'server', 'invalid', 'server_foreign_ca.crt')
FOREIGN_KEYFILE = os.path.join(TLS_DATA, 'server', 'invalid', 'server_foreign_ca.key')


@contextlib.contextmanager
def tls_server(certfile, keyfile):
    """Accept TLS connections on loopback and yield the port."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    listener = socket.create_server(('127.0.0.1', 0))
    listener.settimeout(0.1)
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            connection.settimeout(2)
            with contextlib.suppress(OSError):
                with context.wrap_socket(connection, server_side=True) as tls:
                    tls.recv(1)
            connection.close()

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stopped.set()
        worker.join(4)
        listener.close()


def test_insecure_skip_tls_verify_accepts_untrusted_server_certificate():
    with tls_server(FOREIGN_CERTFILE, FOREIGN_KEYFILE) as port:
        client = ModbusClientTCP(ipaddr='127.0.0.1', ipport=port, timeout=2, tls=True,
                                 insecure_skip_tls_verify=True)
        client.connect()
        assert client.is_connected()
        client.disconnect()


def test_default_rejects_untrusted_server_certificate():
    with tls_server(FOREIGN_CERTFILE, FOREIGN_KEYFILE) as port:
        client = ModbusClientTCP(ipaddr='127.0.0.1', ipport=port, timeout=2, tls=True)
        with pytest.raises(ModbusClientError, match='CERTIFICATE_VERIFY_FAILED'):
            client.connect()
