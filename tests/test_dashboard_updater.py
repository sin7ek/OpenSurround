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


def test_channel_defaults_to_development(tmp_path):
    repo(tmp_path)
    assert updater.selected_channel(tmp_path)=="development"

def test_channel_persists_without_checkout_change(tmp_path,monkeypatch):
    git=repo(tmp_path)
    old=git("rev-parse","HEAD")
    monkeypatch.setattr(updater,"active",lambda:False)
    monkeypatch.setattr(updater,"STATE",tmp_path/"updater-state")
    updater.set_channel(tmp_path,"main")
    assert updater.selected_channel(tmp_path)=="main"
    assert git("branch","--show-current")==updater.BRANCH
    assert git("rev-parse","HEAD")==old
    assert updater.status()=={"state":"idle","channel":"main"}
    updater.set_channel(tmp_path,"development")
    assert updater.selected_channel(tmp_path)=="development"

def test_invalid_channel_rejected(tmp_path):
    repo(tmp_path)
    with pytest.raises(ValueError,match="Unknown update channel"):
        updater.set_channel(tmp_path,"other")

def test_channel_change_blocked_when_updating(tmp_path,monkeypatch):
    repo(tmp_path)
    monkeypatch.setattr(updater,"active",lambda:True)
    with pytest.raises(RuntimeError,match="already running"):
        updater.set_channel(tmp_path,"main")

def test_channel_check_blocks_older_commit(tmp_path,monkeypatch):
    git=repo(tmp_path)
    old=git("rev-parse","HEAD")
    git("config","--local","ows.updateChannel","main")
    (tmp_path/"tracked").write_text("new")
    git("commit","-am","development change")
    installed=git("rev-parse","HEAD")
    original=updater.git
    def fake_fetch(root,*args,**kwargs):
        if "fetch" in args:
            assert args[-1]=="refs/heads/main"
            git("update-ref","FETCH_HEAD",old)
            return ""
        return original(root,*args,**kwargs)
    monkeypatch.setattr(updater,"git",fake_fetch)
    info=updater.check(tmp_path)
    assert info["state"]=="blocked"
    assert info["channel"]=="main"
    assert info["manual_required"]
    assert git("rev-parse","HEAD")==installed
