"""Check that points stay dirty until the request that carries them is written."""
import pytest

from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
from sunspec2.modbus.modbus import ModbusClientException
from sunspec2.tests.loopback_device import loopback_device, M123_ADDR

WMAXLIMPCT = M123_ADDR + 5
WMAXLIM_ENA = M123_ADDR + 9


def scanned_model_123(port):
    """Scan the loopback device and return its model 123."""
    d = SunSpecModbusClientDeviceTCP(ipport=port)
    d.scan()
    return d.models[123][0]


def test_failed_write_keeps_points_dirty():
    with loopback_device() as (device, port):
        m = scanned_model_123(port)
        m.WMaxLimPct.value = 50
        m.WMaxLim_Ena.value = 1
        device.reject_writes = 1
        with pytest.raises(ModbusClientException):
            m.write()
        assert m.WMaxLimPct.dirty
        assert m.WMaxLim_Ena.dirty


def test_retry_after_failed_write_sends_every_point():
    with loopback_device() as (device, port):
        m = scanned_model_123(port)
        m.WMaxLimPct.value = 50
        m.WMaxLim_Ena.value = 1
        device.reject_writes = 1
        with pytest.raises(ModbusClientException):
            m.write()
        m.write()
        assert device.regs[WMAXLIMPCT] == 50
        assert device.regs[WMAXLIM_ENA] == 1
        assert not m.WMaxLimPct.dirty
        assert not m.WMaxLim_Ena.dirty


def test_failure_of_second_request_keeps_only_its_points_dirty():
    with loopback_device() as (device, port):
        m = scanned_model_123(port)
        m.WMaxLimPct.value = 50
        m.WMaxLim_Ena.value = 1
        # WMaxLimPct and WMaxLim_Ena are not adjacent, so they go in two requests; reject the second
        device.replies[(6, WMAXLIM_ENA)] = b'\x86\x04'
        with pytest.raises(ModbusClientException):
            m.write()
        assert device.regs[WMAXLIMPCT] == 50
        assert not m.WMaxLimPct.dirty
        assert m.WMaxLim_Ena.dirty


def test_successful_write_marks_points_written():
    with loopback_device() as (device, port):
        m = scanned_model_123(port)
        m.WMaxLimPct.value = 50
        m.write()
        assert device.regs[WMAXLIMPCT] == 50
        assert not m.WMaxLimPct.dirty
        requests = len(device.requests)
        m.write()
        assert len(device.requests) == requests
