import sys
import subprocess
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import dashboard_updater as updater

def repo(tmp_path):
    def git(*args):
        return subprocess.check_output(["git",*args],cwd=tmp_path,text=True).strip()
    git("init","-b",updater.BRANCH)
    git("config","user.email","test@example.invalid")
    git("config","user.name","Test")
    git("remote","add","origin",updater.REMOTE)
    (tmp_path/"tracked").write_text("original")
    git("add","tracked")
    git("commit","-m","initial")
    return git

def test_clean_checkout_and_untracked_data(tmp_path):
    git=repo(tmp_path)
    (tmp_path/"local-config").write_text("keep")
    assert updater.clean(tmp_path)==git("rev-parse","HEAD")

def test_dirty_checkout_rejected(tmp_path):
    repo(tmp_path)
    (tmp_path/"tracked").write_text("changed")
    with pytest.raises(RuntimeError,match="Tracked local changes"):
        updater.clean(tmp_path)

def test_wrong_origin_rejected(tmp_path):
    git=repo(tmp_path)
    git("remote","set-url","origin","https://example.invalid/repo.git")
    with pytest.raises(RuntimeError,match="Unexpected origin"):
        updater.clean(tmp_path)

def test_wrong_branch_rejected(tmp_path):
    git=repo(tmp_path)
    git("checkout","-b","other")
    with pytest.raises(RuntimeError,match="development branch"):
        updater.clean(tmp_path)
