"""Check computed values when a scale factor is not available."""
import struct

from sunspec2 import device


def test_constant_scale_factor_survives_unimplemented_reading():
    m = device.Model(model_id=305)
    lat = m.points['Lat']
    lat.set_mb(struct.pack('>l', 377749000))
    assert lat.cvalue == 37.7749
    lat.set_mb(struct.pack('>l', -2147483648))  # not implemented
    assert lat.cvalue is None
    lat.set_mb(struct.pack('>l', 377749000))
    assert lat.cvalue == 37.7749


def test_unimplemented_scale_factor_point_gives_no_computed_value():
    m = device.Model(model_id=103)
    m.points['W_SF'].set_mb(struct.pack('>h', -32768))  # not implemented
    m.points['W'].set_mb(struct.pack('>h', 12345))
    assert m.points['W'].value == 12345
    assert m.points['W'].cvalue is None


def test_scale_factor_point_is_read_again_after_unimplemented_value():
    m = device.Model(model_id=103)
    m.points['W_SF'].set_mb(struct.pack('>h', -2))
    m.points['W'].set_mb(struct.pack('>h', -32768))  # not implemented
    assert m.points['W'].cvalue is None
    m.points['W_SF'].set_mb(struct.pack('>h', -1))
    m.points['W'].set_mb(struct.pack('>h', 12345))
    assert m.points['W'].cvalue == 1234.5
