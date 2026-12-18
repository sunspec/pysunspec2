"""Check that the Modbus clients reject responses that do not answer the request."""
import struct

import pytest
import serial

import sunspec2.modbus.modbus as modbus_client
import sunspec2.tests.mock_port as MockPort
from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
from sunspec2.modbus.modbus import ModbusClientError, ModbusClientException
from sunspec2.tests.loopback_device import loopback_device, M123_ADDR

WMAXLIMPCT = M123_ADDR + 5


def registers(func, *values):
    """Return a read response PDU carrying values."""
    return struct.pack('>BB%dH' % len(values), func, len(values) * 2, *values)


def test_tcp_read_rejects_fewer_registers_than_requested():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(3, 40000)] = registers(3, 0x5375)
        with pytest.raises(ModbusClientError, match='format error'):
            client.read(40000, 2)


def test_tcp_read_rejects_more_registers_than_requested():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(3, 40000)] = registers(3, 0x5375, 0x6E53, 1)
        with pytest.raises(ModbusClientError, match='format error'):
            client.read(40000, 2)


def test_tcp_read_rejects_byte_count_that_disagrees_with_data():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(3, 40000)] = b'\x03\x04' + b'Su'  # byte count 4, two data bytes
        with pytest.raises(ModbusClientError, match='format error'):
            client.read(40000, 2)


def test_tcp_read_rejects_other_function_code():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(3, 40000)] = registers(4, 0x5375, 0x6E53)
        with pytest.raises(ModbusClientError, match='format error'):
            client.read(40000, 2)


def test_tcp_read_raises_exception_code_zero_as_modbus_exception():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(3, 40000)] = b'\x83\x00'
        with pytest.raises(ModbusClientException):
            client.read(40000, 2)


def test_tcp_rejected_response_closes_connection():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        client.connect()
        device.replies[(3, 40000)] = registers(3, 0x5375)
        with pytest.raises(ModbusClientError):
            client.read(40000, 2)
        assert client.socket is None
        assert client.read(40000, 2) == b'SunS'


def test_short_model_read_raises_instead_of_keeping_old_values():
    with loopback_device() as (device, port):
        d = SunSpecModbusClientDeviceTCP(ipport=port)
        d.scan()
        m = d.models[123][0]
        device.regs[WMAXLIMPCT] = 77
        device.replies[(3, M123_ADDR)] = registers(3, 123, 24, 0, 0)
        with pytest.raises(ModbusClientError, match='format error'):
            m.read()
        m.read()
        assert m.WMaxLimPct.value == 77


def test_tcp_multiple_write_rejects_response_for_other_registers():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(16, WMAXLIMPCT)] = struct.pack('>BHH', 16, WMAXLIMPCT, 1)
        with pytest.raises(ModbusClientError, match='format error'):
            client.write(WMAXLIMPCT, b'\x00\x32\x00\x00')


def test_tcp_single_write_rejects_response_with_other_value():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        device.replies[(6, WMAXLIMPCT)] = struct.pack('>BHH', 6, WMAXLIMPCT, 0)
        with pytest.raises(ModbusClientError, match='format error'):
            client.write(WMAXLIMPCT, b'\x00\x32')


def test_tcp_writes_accept_matching_responses():
    with loopback_device() as (device, port):
        client = modbus_client.ModbusClientTCP(ipport=port)
        client.write(WMAXLIMPCT, b'\x00\x32')
        client.write(WMAXLIMPCT, b'\x00\x33\x00\x01')
        assert device.regs[WMAXLIMPCT] == 0x33
        assert device.regs[WMAXLIMPCT + 1] == 1


def rtu_frame(*parts):
    """Return an RTU frame of parts with its CRC."""
    body = b''.join(parts)
    return body + struct.pack('>H', modbus_client.computeCRC(body))


def rtu_client(monkeypatch, frame):
    monkeypatch.setattr(serial, 'Serial', MockPort.mock_port)
    client = modbus_client.ModbusClientRTU(name='COM2')
    client.serial.buffer.extend([frame[:5], frame[5:]])
    return client


def test_rtu_read_rejects_response_from_other_slave(monkeypatch):
    client = rtu_client(monkeypatch, rtu_frame(b'\x02\x03\x04', b'SunS'))
    with pytest.raises(ModbusClientError, match='format error'):
        client.read(1, 40000, 2)


def test_rtu_read_rejects_other_function_code(monkeypatch):
    client = rtu_client(monkeypatch, rtu_frame(b'\x01\x04\x04', b'SunS'))
    with pytest.raises(ModbusClientError, match='format error'):
        client.read(1, 40000, 2)


def test_rtu_read_rejects_fewer_registers_than_requested(monkeypatch):
    client = rtu_client(monkeypatch, rtu_frame(b'\x01\x03\x02', b'Su'))
    with pytest.raises(ModbusClientError, match='format error'):
        client.read(1, 40000, 2)


def test_rtu_read_accepts_matching_response(monkeypatch):
    client = rtu_client(monkeypatch, rtu_frame(b'\x01\x03\x04', b'SunS'))
    assert client.read(1, 40000, 2) == b'SunS'
