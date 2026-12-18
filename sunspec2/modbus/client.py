"""
    Copyright (C) 2020 SunSpec Alliance

    Permission is hereby granted, free of charge, to any person obtaining a
    copy of this software and associated documentation files (the "Software"),
    to deal in the Software without restriction, including without limitation
    the rights to use, copy, modify, merge, publish, distribute, sublicense,
    and/or sell copies of the Software, and to permit persons to whom the
    Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included
    in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
    THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
    FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
    IN THE SOFTWARE.
"""

import time
import uuid
from sunspec2 import mdef, device, mb
import sunspec2.modbus.modbus as modbus_client
from sunspec2.modbus.modbus import CLIENT_CERTFILE, CLIENT_KEYFILE, CAFILE

TEST_NAME = 'test_name'

modbus_rtu_clients = {}

# Reference for SVP driver
MAPPED = 'Mapped SunSpec Device'
RTU = 'Modbus RTU'
TCP = 'Modbus TCP'


class SunSpecModbusClientError(Exception):
    pass


class SunSpecModbusValueError(Exception):
    pass


class SunSpecModbusClientTimeout(SunSpecModbusClientError):
    pass


class SunSpecModbusClientException(SunSpecModbusClientError):
    pass


class SunSpecModbusClientPoint(device.Point):

    def read(self):
        data = self.model.device.read(self.model.model_addr + self.offset, self.len)
        self.set_mb(data=data, dirty=False)

    def write(self):
        """Write the point to the physical device"""
        try:
            data = self.info.to_data(self.value, int(self.len) * 2)
        except Exception as e:
            raise SunSpecModbusValueError('Point value error for %s %s: %s' % (self.pdef.get(mdef.NAME), self.value,
                                                                               str(e)))
        model_addr = self.model.model_addr
        point_offset = self.offset
        addr = model_addr + point_offset
        self.model.device.write(addr, data)
        self.dirty = False


class SunSpecModbusClientGroup(device.Group):

    def __init__(self, gdef=None, model=None, model_offset=0, group_len=0, data=None, data_offset=0, group_class=None,
                 point_class=None, index=None):

        device.Group.__init__(self, gdef=gdef, model=model, model_offset=model_offset, group_len=group_len,
                              data=data, data_offset=data_offset, group_class=group_class, point_class=point_class,
                              index=index)

    def read(self, len=None):
        if len is None:
            len = self.len
        # check if currently connected
        connected = self.model.device.is_connected()
        if not connected:
            self.model.device.connect()

        if self.access_regions:
            data = bytearray()
            for region in self.access_regions:
                data += self.model.device.read(self.model.model_addr + self.offset + region[0], region[1])
            data = bytes(data)
        else:
            data = self.model.device.read(self.model.model_addr + self.offset, len)
        self.set_mb(data=data, dirty=False)

        # disconnect if was not connected
        if not connected:
            self.model.device.disconnect()

    def write(self):
        start_addr = next_addr = self.model.model_addr + self.offset
        data = b''
        pending = []
        start_addr, next_addr, data = self.write_points(start_addr, next_addr, data, pending)
        if data:
            self._write_pending(start_addr, data, pending)

    def _write_pending(self, start_addr, data, pending):
        """Write one request of point data, then mark the points it carries as written.

        If the write raises, the points stay dirty so that the next write() sends them again.
        """
        self.model.device.write(start_addr, data)
        for point in pending:
            point.dirty = False
        pending.clear()

    def write_points(self, start_addr=None, next_addr=None, data=None, pending=None):
        """
        Write all points that have been modified since the last write operation to the physical device.

        Contiguous dirty points are combined into one request. The data of the last request is returned
        unwritten so that the caller can extend it with the points of the following groups. The points
        carried by that data are appended to pending and stay dirty until the caller writes the data.
        """
        if pending is None:
            pending = []

        for name, point in self.points.items():
            model_addr = self.model.model_addr
            point_offset = point.offset
            point_addr = model_addr + point_offset
            if data and (not point.dirty or point_addr != next_addr):
                self._write_pending(start_addr, data, pending)
                data = b''
            if point.dirty:
                point_len = point.len
                try:
                    point_data = point.info.to_data(point.value, int(point_len) * 2)
                except Exception as e:
                    raise SunSpecModbusValueError('Point value error for %s %s: %s' % (name, point.value, str(e)))
                if not data:
                    start_addr = point_addr
                next_addr = point_addr + point_len
                data += point_data
                pending.append(point)

        for name, group in self.groups.items():
            if isinstance(group, list):
                for g in group:
                    start_addr, next_addr, data = g.write_points(start_addr, next_addr, data, pending)
            else:
                start_addr, next_addr, data = group.write_points(start_addr, next_addr, data, pending)

        return start_addr, next_addr, data


class SunSpecModbusClientModel(SunSpecModbusClientGroup):
    def __init__(self, model_id=None, model_addr=0, model_len=0, model_def=None, data=None, mb_device=None,
                 group_class=SunSpecModbusClientGroup, point_class=SunSpecModbusClientPoint):
        self.model_id = model_id
        self.model_addr = model_addr
        self.model_len = model_len
        self.model_def = model_def
        self.error_info = ''
        self.mid = None
        self.device = mb_device
        self.model = self

        gdef = None
        try:
            if self.model_def is None:
                self.model_def = device.get_model_def(model_id)
            if self.model_def is not None:
                gdef = self.model_def.get(mdef.GROUP)
        except Exception as e:
            self.add_error(str(e))

        # determine largest point index that contains a group len
        group_len_points_index = mdef.get_group_len_points_index(gdef)
        # if data len < largest point index that contains a group len, read the rest of the point data
        data_regs = len(data)/2
        remaining = group_len_points_index - data_regs
        if remaining > 0:
            points_data = self.device.read(self.model_addr + data_regs, remaining)
            data += points_data

        SunSpecModbusClientGroup.__init__(self, gdef=gdef, model=self.model, model_offset=0, group_len=self.model_len,
                                          data=data, data_offset=0, group_class=group_class, point_class=point_class)

        if self.model_len is not None:
            self.len = self.model_len

        if self.model_len and self.len:
            if self.model_len != self.len:
                self.add_error('Model error: Discovered length %s does not match computed length %s' %
                               (self.model_len, self.len))

    def add_error(self, error_info):
        self.error_info = '%s%s\n' % (self.error_info, error_info)

    def read(self, len=None):
        SunSpecModbusClientGroup.read(self, len=self.len + 2)


class SunSpecModbusClientDevice(device.Device):
    def __init__(self, model_class=SunSpecModbusClientModel):
        device.Device.__init__(self, model_class=model_class)
        self.did = str(uuid.uuid4())
        self.retry_count = 2
        self.base_addr_list = [40000, 0, 50000]
        self.base_addr = None

    def connect(self):
        pass

    def disconnect(self):
        pass

    def is_connected(self):
        return True

    def close(self):
        pass

    # must be overridden by Modbus protocol implementation
    def read(self, addr, count):
        return ''

    # must be overridden by Modbus protocol implementation
    def write(self, addr, data):
        return

    def scan(self, progress=None, delay=None, connect=True, full_model_read=True):
        """Scan all the models of the physical device and create the
        corresponding model objects within the device object based on the
        SunSpec model definitions.
        """
        self.base_addr = None
        self.delete_models()

        data = ''
        error = ''
        connected = False

        if connect and not self.is_connected():
            self.connect()
            connected = True

            if delay is not None:
                time.sleep(delay)

        error_dict = {}
        if self.base_addr is None:
            for addr in self.base_addr_list:
                error_dict[addr] = ''
                try:
                    data = self.read(addr, 3)
                    if data:
                        if data[:4] == b'SunS':
                            self.base_addr = addr
                            break
                        else:
                            error_dict[addr] = 'Device responded - not SunSpec register map'
                    else:
                        error_dict[addr] = 'Data time out'
                except SunSpecModbusClientError as e:
                    error_dict[addr] = str(e)
                except modbus_client.ModbusClientTimeout as e:
                    error_dict[addr] = str(e)
                except modbus_client.ModbusClientException as e:
                    error_dict[addr] = str(e)
                except Exception as e:
                    error_dict[addr] = str(e)

                if delay is not None:
                    time.sleep(delay)

        error = 'Error scanning SunSpec base addresses. \n'
        for k, v in error_dict.items():
            error += 'Base address %s error = %s. \n' % (k, v)

        if self.base_addr is not None:
            model_id_data = data[4:6]
            model_id = mb.data_to_u16(model_id_data)
            addr = self.base_addr + 2

            mid = 0
            while model_id != mb.SUNS_END_MODEL_ID:
                # A non-terminal model needs both an ID and a length register.
                if addr == 0xffff:
                    break
                # read model and model len separately due to some devices not supplying
                # count for the end model id
                model_len_data = self.read(addr + 1, 1)
                if model_len_data and len(model_len_data) == 2:
                    if progress is not None:
                        cont = progress('Scanning model %s' % model_id)
                        if not cont:
                            raise SunSpecModbusClientError('Device scan terminated')
                    model_len = mb.data_to_u16(model_len_data)
                    # blank registers are not a model
                    if model_id == 0 and model_len == 0:
                        break

                    # read model data
                    ### model_data = self.read(addr, model_len + 2)
                    model_data = model_id_data + model_len_data
                    model = self.model_class(model_id=model_id, model_addr=addr, model_len=model_len, data=model_data,
                                             mb_device=self)
                    if full_model_read and model.model_def:
                        model.read()
                    model.mid = '%s_%s' % (self.did, mid)
                    mid += 1
                    self.add_model(model)

                    addr += model_len + 2
                    # no model follows the last register
                    if addr > 0xffff:
                        break
                    model_id_data = self.read(addr, 1)
                    if model_id_data and len(model_id_data) == 2:
                        model_id = mb.data_to_u16(model_id_data)
                    else:
                        break
                else:
                    break

                if delay is not None:
                    time.sleep(delay)

        else:
            raise SunSpecModbusClientError(error)

        if connected:
            self.disconnect()


class SunSpecModbusClientDeviceTCP(SunSpecModbusClientDevice):
    def __init__(self, slave_id=1, ipaddr='127.0.0.1', ipport=502, timeout=None, ctx=None, trace_func=None,
                 tls=False, cafile=None, certfile=None, keyfile=None, insecure_skip_tls_verify=False,
                 max_count=modbus_client.REQ_COUNT_MAX, max_write_count=modbus_client.REQ_WRITE_COUNT_MAX,
                 model_class=SunSpecModbusClientModel, force_multi_write=False):
        SunSpecModbusClientDevice.__init__(self, model_class=model_class)

        self.slave_id = slave_id
        self.ipaddr = ipaddr
        self.ipport = ipport
        self.timeout = timeout
        self.ctx = ctx
        self.socket = None
        self.trace_func = trace_func
        self.max_count = max_count
        self.tls = tls
        self.cafile = cafile
        self.certfile = certfile
        self.keyfile = keyfile
        self.insecure_skip_tls_verify = insecure_skip_tls_verify
        self.max_write_count = max_write_count

        self.client = modbus_client.ModbusClientTCP(slave_id=slave_id, ipaddr=ipaddr, ipport=ipport, timeout=timeout,
                                                    ctx=ctx, trace_func=trace_func,
                                                    tls=tls, cafile=cafile, certfile=certfile, keyfile=keyfile,
                                                    insecure_skip_tls_verify=insecure_skip_tls_verify,
                                                    max_count=max_count,
                                                    max_write_count=max_write_count,
                                                    force_multi_write=force_multi_write)

        if self.client is None:
            raise SunSpecModbusClientError('No modbus tcp client set for device')

    def connect(self, timeout=None):
        self.client.connect(timeout)

    def disconnect(self):
        self.client.disconnect()

    def is_connected(self):
        return self.client.is_connected()

    def read(self, addr, count, op=modbus_client.FUNC_READ_HOLDING):
        return self.client.read(addr, count, op)

    def write(self, addr, data):
        return self.client.write(addr, data)


class SunSpecModbusClientDeviceRTU(SunSpecModbusClientDevice):
    """Provides access to a Modbus RTU device.
    Parameters:
        slave_id :
            Modbus slave id.
        name :
            Name of the serial port such as 'com4' or '/dev/ttyUSB0'.
        baudrate :
            Baud rate such as 9600 or 19200. Default is 9600 if not specified.
        parity :
            Parity. Possible values:
                :const:`sunspec.core.modbus.client.PARITY_NONE`,
                :const:`sunspec.core.modbus.client.PARITY_EVEN` Defaulted to
                :const:`PARITY_NONE`.
        timeout :
            Modbus request timeout in seconds. Fractional seconds are permitted
            such as .5.
        ctx :
            Context variable to be used by the object creator. Not used by the
            modbus module.
        trace_func :
            Trace function to use for detailed logging. No detailed logging is
            perform is a trace function is not supplied.
        max_count :
            Maximum register count for a single Modbus request.
    Raises:
        SunSpecModbusClientError: Raised for any general modbus client error.
        SunSpecModbusClientTimeoutError: Raised for a modbus client request timeout.
        SunSpecModbusClientException: Raised for an exception response to a modbus
            client request.
    """

    def __init__(self, slave_id, name, baudrate=None, parity=None, timeout=None, ctx=None, trace_func=None,
                 max_count=modbus_client.REQ_COUNT_MAX, max_write_count=modbus_client.REQ_WRITE_COUNT_MAX,
                 model_class=SunSpecModbusClientModel):
        # test if this super class init is needed
        SunSpecModbusClientDevice.__init__(self, model_class=model_class)
        self.slave_id = slave_id
        self.name = name
        self.client = None
        self.ctx = ctx
        self.trace_func = trace_func
        self.max_count = max_count
        self.max_write_count = max_write_count

        self.client = modbus_client.modbus_rtu_client(name, baudrate, parity, timeout)
        if self.client is None:
            raise SunSpecModbusClientError('No modbus rtu client set for device')
        self.client.add_device(self.slave_id, self)

    def open(self):
        self.client.open()

    def close(self):
        """Close the device. Called when device is no longer in use.
        """

        if self.client:
            self.client.remove_device(self.slave_id)

    def read(self, addr, count, op=modbus_client.FUNC_READ_HOLDING):
        """Read Modbus device registers.
        Parameters:
            addr :
                Starting Modbus address.
            count :
                Read length in Modbus registers.
            op :
                Modbus function code for request.
        Returns:
            Byte string containing register contents.
        """

        return self.client.read(self.slave_id, addr, count, op=op, max_count=self.max_count)

    def write(self, addr, data):
        """Write Modbus device registers.
        Parameters:
            addr :
                Starting Modbus address.
            count :
                Byte string containing register contents.
        """

        return self.client.write(self.slave_id, addr, data, max_write_count=self.max_write_count)
