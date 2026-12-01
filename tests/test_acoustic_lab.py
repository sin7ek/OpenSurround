import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from acoustic_lab import parse_profile, unpack_pcm, levels, AcousticLab

def profile(serial="123", marked=False):
    return ('"Sens Factor =-1.303dB, SERNO: '+serial+'"\n'
            +('"Auto-generated 90-degree calibration file"\n' if marked else "")
            +"\n".join(f"{i*10}\t0.5" for i in range(1,21)))

def test_calibration_import(tmp_path):
    lab=AcousticLab(tmp_path)
    assert lab.import_profile(profile(),0)["sensitivity_factor_db"] == -1.303
    lab.import_profile(profile(marked=True),90)
    assert len(lab.profiles())==2
    with pytest.raises(ValueError):
        lab.import_profile(profile("456"),90)
    with pytest.raises(ValueError):
        parse_profile(profile(marked=True),0)
    with pytest.raises(ValueError):
        parse_profile(profile()+"\n200 1",0)
    with pytest.raises(ValueError):
        parse_profile(profile()+"\n300 nan",0)

def test_signed_pcm():
    values=[-8388608,8388607,-1,0,4194304,-4194304]
    raw=b"".join(v.to_bytes(3,"little",signed=True) for v in values)
    data=unpack_pcm(raw)
    np.testing.assert_array_equal(data,np.array(values).reshape(-1,2)/8388608)
    result=levels(data)
    assert result[0]["clipped_samples"]==1
    assert result[1]["clipped_samples"]==1
    assert result[0]["peak_dbfs"]==0
    with pytest.raises(ValueError):
        unpack_pcm(raw[:-1])
