import importlib.util
from pathlib import Path
import pytest
from opensurround.config import load_config

spec = importlib.util.spec_from_file_location("ows_network_policy", Path(__file__).resolve().parents[1] / "tools" / "ows-network-policy.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

def test_policy_is_scoped_and_offline():
    rules = policy.rules({"macs": ["aa:bb:cc:dd:ee:ff"], "internet": False})
    assert "aa:bb:cc:dd:ee:ff" in rules
    assert 'iifname != "wlp2s0" counter drop' in rules
    assert 'iifname "wlp2s0" ether saddr != @approved counter drop' in rules
    assert 'iifname "wlp2s0" counter drop' in rules
    assert 'oifname "wlp2s0" counter drop' in rules
    assert 'iifname @discovery udp dport 67 return' in rules
    assert "flush ruleset" not in rules

def test_optional_internet_keeps_lan_restricted():
    rules = policy.rules({"macs": [], "internet": True})
    assert "192.168.0.0/16" in rules
    assert 'oifname != "enp3s0" counter drop' in rules
    assert 'meta nfproto ipv6 counter drop' in rules

def test_explicit_ids_enable_restriction(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[endpoints.front]\nmatch_client_id = "abc"\nsource_channels = [0,1]\n')
    assert load_config(p).strict_client_ids is True
    p.write_text('[endpoints.front]\nmatch_name = "front"\nsource_channels = [0,1]\n')
    assert load_config(p).strict_client_ids is False
    p.write_text('[server]\nstrict_client_ids = true\n[endpoints.front]\nmatch_name = "front"\nsource_channels = [0,1]\n')
    with pytest.raises(ValueError):
        load_config(p)
