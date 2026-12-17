"""Exercise write-function selection against a loopback Modbus TCP peer."""
import contextlib
import socket
import struct
import threading

import pytest

from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
from sunspec2.modbus.modbus import ModbusClientTCP, ModbusClientTimeout


@contextlib.contextmanager
def write_server(accept_single=True):
    requests = []
    errors = []
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    listener.settimeout(0.1)
    stopped = threading.Event()

    def receive(connection, count):
        data = b''
        while len(data) < count:
            chunk = connection.recv(count - len(data))
            if not chunk:
                return None
            data += chunk
        return data

    def serve():
        try:
            while not stopped.is_set():
                try:
                    connection, _ = listener.accept()
                    break
                except socket.timeout:
                    continue
            else:
                return
            with connection:
                connection.settimeout(3)
                while True:
                    header = receive(connection, 7)
                    if header is None:
                        break
                    transaction, protocol, length, unit = struct.unpack('>HHHB', header)
                    pdu = receive(connection, length - 1)
                    requests.append((unit, pdu))
                    if pdu[0] == 6 and not accept_single:
                        # Model the reported ECU-R: it does not answer FC 0x06.
                        continue
                    response = pdu[:5]
                    connection.sendall(struct.pack('>HHHB', transaction, protocol,
                                                   len(response) + 1, unit) + response)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        yield listener.getsockname()[1], requests
    finally:
        stopped.set()
        worker.join(4)
        listener.close()
        assert not worker.is_alive()
        assert not errors


def test_reported_single_write_timeout():
    with write_server(accept_single=False) as (port, requests):
        client = ModbusClientTCP(ipport=port, timeout=0.1)
        with pytest.raises(ModbusClientTimeout):
            client.write(100, b'\x00\x64')
    assert requests == [(1, b'\x06\x00\x64\x00\x64')]


@pytest.mark.parametrize('client_type', [ModbusClientTCP, SunSpecModbusClientDeviceTCP])
def test_force_multi_write_single_register(client_type):
    with write_server(accept_single=False) as (port, requests):
        client = client_type(ipport=port, timeout=1, force_multi_write=True)
        client.write(100, b'\x00\x64')
    assert requests == [(1, b'\x10\x00\x64\x00\x01\x02\x00\x64')]


@pytest.mark.parametrize('force_multi_write', [False, True])
@pytest.mark.parametrize('values', [b'\x00\x64', b'\x00\x64\x00\xc8'])
def test_default_and_multiple_writes(force_multi_write, values):
    with write_server() as (port, requests):
        client = ModbusClientTCP(ipport=port, timeout=1,
                                 force_multi_write=force_multi_write)
        client.write(100, values)
    if len(values) == 2 and not force_multi_write:
        assert requests == [(1, b'\x06\x00\x64' + values)]
    else:
        assert requests == [(1, b'\x10\x00\x64' +
                             struct.pack('>HB', len(values) // 2, len(values)) + values)]
