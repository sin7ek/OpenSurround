import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("endpoint_dashboard", Path(__file__).resolve().parents[1] / "tools" / "endpoint_dashboard.py")
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

def test_snapshot(monkeypatch, tmp_path):
    def command(*args):
        if args[0] == "iw":
            return "Station aa:bb:cc:dd:ee:ff (on wlp2s0)\n\tsignal: -43 dBm\n\ttx retries: 4\n", None
        if args[0] == "ip":
            return "10.77.0.21 lladdr aa:bb:cc:dd:ee:ff REACHABLE", None
        if args[1] == "-tnH":
            return "0 123 10.77.0.1:8927 10.77.0.21:45678\n", None
        return "LISTEN 0 128 10.77.0.1:8927 0.0.0.0:*", None
    monkeypatch.setattr(dashboard, "run", command)
    log = tmp_path / "audio.log"
    log.write_text("[abc] Received client/hello: ClientHelloPayload(name='Nokia1',\n[abc] Discarding late chunk\n[abc] Send summary role=player\n")
    data = dashboard.snapshot({"server":{"port":8927},"endpoints":{"front":{"match_client_id":"abc","source_channels":[0,1]}}}, log, "wlp2s0")
    assert data["listening"]
    assert data["sockets"]["10.77.0.21"]["send_q"] == 123
    assert data["stations"][0]["ip"] == "10.77.0.21"
    assert data["endpoints"][0]["player"] == "Nokia1"
    assert data["endpoints"][0]["late_chunks_in_tail"] == 1

def test_missing_diagnostics(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard, "run", lambda *args: ("", "unavailable"))
    data = dashboard.snapshot({"server":{"port":8927}}, tmp_path / "missing", "wlp2s0")
    assert data["listening"] is None
    assert data["errors"]["wifi"]
    assert data["errors"]["log"]
    assert data["sockets"] == {}


def test_quiet_polling_ui_contract():
    html=dashboard.HTML
    assert 'id="quietBenchmark"' in html
    assert "'/api/status/light'" in html
    assert "&&lastStressActive" in html
    assert "stressView({...d,engine:{available:false}})" in html
    assert "if(!lastStressActive){lastFullRefresh=0;refreshAgain=true}" in html

def test_history_cache_updates_on_new_completed_job(tmp_path):
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
    from control_center import Monitor
    monitor=Monitor(tmp_path/"history.sqlite")
    empty=monitor.record({})
    assert empty==[]
    assert monitor.record({}) is empty
    job={"test":{"kind":"audio","active":False,"exit_code":0,"started":123}}
    records=monitor.record(job)
    assert len(records)==1 and records[0]["state"]=="completed"
    assert monitor.record(job) is records
