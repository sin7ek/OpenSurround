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


def test_rename_and_default(tmp_path):
    library = MeasurementLibrary(tmp_path)
    run = library.save({"kind":"combined","correlation":.8,"points":[[20,-5]]})
    assert run["label"].endswith(" | combined")
    renamed = library.rename(run["id"], "Corrected label")
    assert renamed == dict(run, label="Corrected label")
    assert MeasurementLibrary(tmp_path).read(run["id"]) == renamed
    assert len(library.list()) == 1
    with pytest.raises(ValueError):
        library.rename(run["id"], " ")
    with pytest.raises(ValueError):
        library.rename("../secret", "test")


def test_protected_reference_and_trash(tmp_path):
    library = MeasurementLibrary(tmp_path)
    run = library.save({"kind":"combined","correlation":.8,"points":[[20,-5]]})
    id = run["id"]
    library.protect(id, True)
    assert MeasurementLibrary(tmp_path).list()[0]["protected"] is True
    with pytest.raises(ValueError):
        library.trash(id)
    assert library.read(id)["protected"] is True
    library.protect(id, False)
    library.trash(id)
    assert library.list() == []
    assert library.trashed()[0]["id"] == id
    library.restore(id)
    assert library.read(id)["points"] == run["points"]
    assert library.trashed() == []
    with pytest.raises(ValueError):
        library.trash("../secret")


def test_session_metadata(tmp_path):
    library = MeasurementLibrary(tmp_path)
    run = library.save({"kind":"combined","correlation":.8,"points":[[20,-5]]},
                       "Baseline", {"session":"Experiment 002", "phase":"135°"})
    assert library.list()[0]["metadata"]["session"] == "Experiment 002"
    updated = library.set_metadata(run["id"], {"session":"Experiment 002","phase":"150°"})
    assert updated["points"] == run["points"]
    assert updated["created"] == run["created"]
    assert library.read(run["id"])["metadata"]["phase"] == "150°"
    with pytest.raises(ValueError):
        library.set_metadata(run["id"], {"phase":150})
    with pytest.raises(ValueError):
        library.set_metadata(run["id"], {"unknown":"x"})
    assert library.read(run["id"]) == updated
