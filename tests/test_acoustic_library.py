import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from acoustic_library import MeasurementLibrary


def test_persistence(tmp_path):
    library = MeasurementLibrary(tmp_path)
    run = library.save({"kind":"left","correlation":.8,"points":[[20,-5],[100,-2]]},"Baseline")
    reopened = MeasurementLibrary(tmp_path)
    assert reopened.read(run["id"]) == run
    assert reopened.list()[0]["label"] == "Baseline"
    assert "20.00000 -5.00000" in reopened.text_export(run["id"])
    with pytest.raises(ValueError):
        reopened.read("../secret")
    with pytest.raises(ValueError):
        reopened.save({}, "x"*121)
