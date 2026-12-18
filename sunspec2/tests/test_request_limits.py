"""Check that the TCP device applies its request size limits."""
from sunspec2.modbus.client import SunSpecModbusClientDeviceTCP
from sunspec2.tests.loopback_device import loopback_device, M123_ADDR


def test_tcp_device_passes_request_limits_to_client():
    d = SunSpecModbusClientDeviceTCP(max_count=20, max_write_count=10)
    assert d.client.max_count == 20
    assert d.client.max_write_count == 10


def test_scan_reads_no_more_than_max_count_registers():
    with loopback_device() as (device, port):
        d = SunSpecModbusClientDeviceTCP(ipport=port, max_count=20)
        d.scan()
        assert d.common[0].DA.value == 1
        assert max(count for func, addr, count in device.requests) == 20


def test_write_sends_no_more_than_max_write_count_registers():
    with loopback_device() as (device, port):
        d = SunSpecModbusClientDeviceTCP(ipport=port, max_write_count=2)
        d.write(M123_ADDR + 2, b'\x00\x01\x00\x02\x00\x03')
        writes = [(addr, count) for func, addr, count in device.requests if func == 16]
        assert writes == [(M123_ADDR + 2, 2), (M123_ADDR + 4, 1)]
        assert [device.regs[M123_ADDR + 2 + i] for i in range(3)] == [1, 2, 3]
