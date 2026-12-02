import sys
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from host_power import request_power

@pytest.mark.parametrize("action,verb",[("reboot","reboot"),("shutdown","poweroff")])
def test_power_command(action,verb):
    with patch("host_power.subprocess.run") as run:
        run.return_value.returncode=0
        assert request_power(action,action,authenticated=True,busy=False,pending=False)["accepted"]
        assert run.call_args.args[0]==("/usr/bin/sudo","-n","/usr/bin/systemctl","--no-block",verb)

@pytest.mark.parametrize("action,confirm,auth,busy,pending",[
    ("reboot","reboot",False,False,False),
    ("shutdown","shutdown",True,True,False),
    ("reboot","reboot",True,False,True),
    ("reboot","shutdown",True,False,False),
    ("shell","shell",True,False,False),
])
def test_power_rejected(action,confirm,auth,busy,pending):
    with patch("host_power.subprocess.run") as run:
        with pytest.raises((ValueError,RuntimeError)):
            request_power(action,confirm,authenticated=auth,busy=busy,pending=pending)
        run.assert_not_called()

def test_power_permission_failure():
    with patch("host_power.subprocess.run") as run:
        run.return_value.returncode=1
        run.return_value.stderr="password required"
        with pytest.raises(RuntimeError,match="password required"):
            request_power("reboot","reboot",authenticated=True,busy=False,pending=False)
