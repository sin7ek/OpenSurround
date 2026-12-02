import hashlib
from types import SimpleNamespace
from aiosendspin.models.types import AudioCodec
from opensurround.protocol_lab import record_audio

def make_row():
    return dict(callbacks=0,frames=0,format_errors=0,callback_error=None,
                timestamp_errors=0,last_end=None,chunks=0,bytes=0,nonzero_chunks=0)

def test_nested_pcm_format():
    row=make_row()
    digest=hashlib.sha256()
    fmt=SimpleNamespace(codec=AudioCodec.PCM,pcm_format=SimpleNamespace(channels=2,bit_depth=16,sample_rate=48000))
    payload=b"\x01\x00\x00\x00"*1200
    record_audio(row,digest,100000,payload,fmt)
    record_audio(row,digest,125000,bytes(4800),fmt)
    assert row["callbacks"]==row["chunks"]==2
    assert row["frames"]==2400
    assert row["bytes"]==9600
    assert row["last_end"]==150000
    assert row["timestamp_errors"]==row["format_errors"]==0
    assert row["nonzero_chunks"]==1
    assert row["callback_error"] is None
    assert digest.hexdigest()==hashlib.sha256(payload+bytes(4800)).hexdigest()

def test_discontinuity():
    row=make_row()
    fmt=SimpleNamespace(codec=AudioCodec.PCM,pcm_format=SimpleNamespace(channels=2,bit_depth=16,sample_rate=48000))
    digest=hashlib.sha256()
    record_audio(row,digest,100000,bytes(4800),fmt)
    record_audio(row,digest,130000,bytes(4800),fmt)
    assert row["timestamp_errors"]==1

def test_invalid_format():
    row=make_row()
    record_audio(row,hashlib.sha256(),0,b"1234",object())
    assert row["format_errors"]==1
    assert row["callback_error"]
    assert row["chunks"]==row["frames"]==0
