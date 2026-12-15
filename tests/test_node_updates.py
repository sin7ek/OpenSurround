import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from node_updates import candidates, NodeUpdates

def test_channels():
    assets=[{"name":"SendspinLite-OWS.apk"},{"name":"update.json"}]
    dev="native-dev-"+"a"*40
    rows=[{"tag_name":dev,"prerelease":True,"assets":assets},{"tag_name":"v1.7-ows.4","prerelease":True,"assets":assets},{"tag_name":"v1.7-ows.3","prerelease":False,"assets":assets}]
    assert list(candidates(rows,"development")) == [dev]
    assert list(candidates(rows,"beta")) == ["v1.7-ows.4"]
    assert list(candidates(rows,"stable")) == ["v1.7-ows.3"]
    with pytest.raises(ValueError):
        list(candidates(rows,"unknown"))

def test_reject_non_ap_targets(tmp_path):
    manager=NodeUpdates(tmp_path)
    for targets in ([],["192.168.1.1"],["10.77.0.1"],["10.77.0.255"]):
        with pytest.raises(ValueError):
            manager.distribute(targets)
    with pytest.raises(RuntimeError):
        manager.distribute(["10.77.0.184"])
