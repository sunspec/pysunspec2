"""The last register can contain an end marker, but not a two-word header."""
import struct

import pytest

from sunspec2.modbus import client
import sunspec2.tests.mock_socket as mock_socket


@pytest.mark.parametrize('last_id', [0xffff, 64002])
def test_scan_last_register(monkeypatch, last_id):
    monkeypatch.setattr(client.SunSpecModbusClientDeviceTCP, 'connect', mock_socket.mock_tcp_connect)
    device = client.SunSpecModbusClientDeviceTCP()
    device.connect()
    word = b'\x00\x00\x00\x00\x00\x05\x01\x03\x02'
    # Signature at 40000, first model at 40002. Its length places the next ID
    # at 65535. Only an end marker is meaningful there; a length cannot follow.
    device.client.socket._set_buffer([
        b'\x00\x00\x00\x00\x00\x09\x01\x03\x06',
        b'SunS' + struct.pack('>H', 64001),
        word, struct.pack('>H', 65535 - 40002 - 2),
        word, struct.pack('>H', last_id),
    ])
    sock = device.client.socket
    try:
        device.scan(full_model_read=False)
        assert [key for key in device.models if isinstance(key, int)] == [64001]
        addresses = [struct.unpack('>H', request[8:10])[0] for request in sock.request]
        assert addresses == [40000, 40003, 65535]
    finally:
        device.disconnect()
