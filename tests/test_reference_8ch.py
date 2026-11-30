from pathlib import Path
import numpy as np
from opensurround.config import load_config
from opensurround.routing import split_int16_interleaved

def test_reference_config_routes_all_eight_channels():
    config = load_config(Path(__file__).resolve().parents[1] / "configs/8ch-demo.toml")
    routes = {ep.name: ep.source_channels for ep in config.endpoints}
    assert routes == {"front": (0,1), "rear": (4,5), "center-sub": (2,3), "height": (6,7)}
    frames = np.arange(8*100, dtype="<i2").reshape(100,8)
    result = split_int16_interleaved(frames.tobytes(), 8, routes)
    for name, pair in routes.items():
        assert result[name] == frames[:, list(pair)].astype("<i2").tobytes()
