import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from terminal_keys import enhance

def test_toolbar_default_hidden():
    html = enhance("<html><head><script>new WebSocket('/ws')</script></head><body></body></html>")
    assert "toggle.checked=false" in html
    assert "bar.hidden=true" in html
    assert "Show extra keys" in html
    assert html.index("window.WebSocket =") < html.index("new WebSocket('/ws')")
    assert "Ctrl+C" in html
    assert "url.host === location.host" in html

def test_reject_unknown_or_double_patch():
    with pytest.raises(ValueError):
        enhance("<html><head></head><body>invalid</body></html>")
    with pytest.raises(ValueError):
        enhance(enhance("<head><script>WebSocket</script></head>"))
