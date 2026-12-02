import argparse
import pytest
from opensurround.rtp_network_probe import target, run


@pytest.mark.parametrize("value", ["8.8.8.8:5004", "127.0.0.1:5004", "192.168.1.2:80", "invalid:5004", "192.168.1.2:65536"])
def test_invalid_target(value):
    with pytest.raises(argparse.ArgumentTypeError):
        target(value)


@pytest.mark.parametrize("value", ["192.168.1.2:5004", "10.0.0.2:5004", "172.16.0.2:5004"])
def test_private_target(value):
    assert target(value) == (value.split(":")[0], 5004)


def test_duplicate_destinations():
    with pytest.raises(ValueError, match="distinct"):
        run([("192.168.1.2", 5004)]*2, 60, 5000, "0.0.0.0")
