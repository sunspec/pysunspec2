"""A SunSpec Modbus TCP device on loopback for client tests.

The register map holds "SunS" at 40000, common model 1 (66 registers), model 123 (24 registers)
and the end model. Every request is recorded, and a test can make the device reject writes or
answer one request with a reply of its choosing.
"""
import contextlib
import socketserver
import struct
import threading

COMMON_ADDR = 40002
M123_ADDR = COMMON_ADDR + 2 + 66
END_ADDR = M123_ADDR + 2 + 24


def default_registers():
    """Return the register map of the loopback device."""
    regs = {40000: 0x5375, 40001: 0x6E53, COMMON_ADDR: 1, COMMON_ADDR + 1: 66}
    regs.update({addr: 0x4141 for addr in range(COMMON_ADDR + 2, COMMON_ADDR + 66)})
    regs.update({COMMON_ADDR + 66: 1, COMMON_ADDR + 67: 0})  # DA, Pad
    regs.update({M123_ADDR: 123, M123_ADDR + 1: 24})
    regs.update({addr: 0 for addr in range(M123_ADDR + 2, M123_ADDR + 26)})
    regs.update({END_ADDR: 0xFFFF, END_ADDR + 1: 0})
    return regs


class LoopbackDevice:
    """State of the loopback device: registers, requests received and scripted faults."""

    def __init__(self):
        self.regs = default_registers()
        self.requests = []      # (function code, address, register count) of every request
        self.reject_writes = 0  # answer this many write requests with exception 4
        self.replies = {}       # (function code, address) -> PDU sent once instead of the normal answer
        self.lock = threading.Lock()

    def answer(self, pdu):
        """Return the response PDU for a request PDU."""
        func = pdu[0]
        with self.lock:
            if func in (3, 4, 16):
                addr, count = struct.unpack('>HH', pdu[1:5])
            else:
                addr, count = struct.unpack('>H', pdu[1:3])[0], 1
            self.requests.append((func, addr, count))
            scripted = self.replies.pop((func, addr), None)
            if scripted is not None:
                return scripted
            if func in (6, 16) and self.reject_writes:
                self.reject_writes -= 1
                return struct.pack('>BB', func | 0x80, 4)
            if func == 6:
                self.regs[addr] = struct.unpack('>H', pdu[3:5])[0]
                return pdu[:5]
            if func == 16:
                for i in range(count):
                    self.regs[addr + i] = struct.unpack('>H', pdu[6 + 2 * i:8 + 2 * i])[0]
                return pdu[:5]
            if not all(a in self.regs for a in range(addr, addr + count)):
                return struct.pack('>BB', func | 0x80, 2)
            values = [self.regs[a] for a in range(addr, addr + count)]
            return struct.pack('>BB%dH' % count, func, count * 2, *values)


@contextlib.contextmanager
def loopback_device():
    """Run a loopback device and yield (device, port)."""
    device = LoopbackDevice()

    class Handler(socketserver.BaseRequestHandler):
        def receive(self, count):
            data = b''
            while len(data) < count:
                chunk = self.request.recv(count - len(data))
                if not chunk:
                    return None
                data += chunk
            return data

        def handle(self):
            while True:
                header = self.receive(7)
                if header is None:
                    return
                transaction, protocol, length, unit = struct.unpack('>HHHB', header)
                response = device.answer(self.receive(length - 1))
                self.request.sendall(struct.pack('>HHHB', transaction, protocol, len(response) + 1, unit) +
                                     response)

    server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield device, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(4)
