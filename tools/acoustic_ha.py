"""Optional, read-only Home Assistant metadata for channel measurements.

The URL and bearer token are server-side configuration. This client only
reads /api/states and retains selected media-player/audio settings, never
the full state list or credentials. HA reports cached device state, not a
direct measurement of amplifier gain or the applied DSP.
"""
import http.client
import json
import math
import os
import re
import time
import stat
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

MAX_STATES_BYTES = 16 * 1024 * 1024
PLAYER = re.compile(r"media_player\.[a-z0-9_]{1,200}\Z")
# Exact entity-ID suffixes expected when MJCumming WiiM entities retain the
# player's object-ID prefix. Entity IDs are user-editable; this is a hint,
# not a verified HA device-registry association.
RELATED = {
    "select": ("eq_preset", "parametric_eq_preset", "peq_preset", "roomfit",
               "room_fit", "roomfit_preset", "roomfit_profile", "channel",
               "audio_output_mode", "audio_input_mode"),
    "number": ("channel_balance", "balance", "pre_gain", "pregain", "gain",
               "subwoofer_level", "bass", "treble"),
    "switch": ("subwoofer", "subwoofer_output", "main_speaker_bass",
               "main_speakers_output_bass", "subwoofer_bypass", "night_mode"),
    "sensor": ("current_input", "multiroom_role"),
}
PLAYER_ATTRS = ("volume_level", "is_volume_muted", "sound_mode", "source",
                "channel_balance", "channel", "eq_preset", "peq_preset",
                "parametric_eq_preset", "roomfit", "pre_gain", "pregain",
                "audio_output_mode", "group_members")


def player_id(value):
    if not isinstance(value, str) or not PLAYER.fullmatch(value):
        raise ValueError("Select a Home Assistant media_player entity")
    return value


def clean_scalar(value):
    # Bounded scalar values only; no track names, tokens, arbitrary attributes.
    if isinstance(value, str):
        return value[:240]
    if type(value) is bool or value is None:
        return value
    if type(value) is int and abs(value) <= 10**12:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    return None


def _timestamps(state):
    return {key: state[key][:64] for key in ("last_changed", "last_updated", "last_reported")
            if isinstance(state.get(key), str)}


def _state_by_id(states):
    return {s["entity_id"]:s for s in states if isinstance(s, dict)
            and isinstance(s.get("entity_id"),str)}


def list_players(states):
    rows = []
    for key, s in _state_by_id(states).items():
        if not PLAYER.fullmatch(key) or key.endswith("_group_master"):
            continue
        attrs = s.get("attributes") or {}
        if not isinstance(attrs, dict):
            attrs = {}
        name = attrs.get("friendly_name")
        rows.append(dict(entity_id=key, name=name[:150] if isinstance(name,str) else key,
                         available=s.get("state") not in ("unavailable","unknown",None)))
    return sorted(rows, key=lambda row: (row["name"].casefold(), row["entity_id"]))


def snapshot(states, entity_id, retrieved_at=None):
    """Filter the HA response; retain the entity IDs and state timestamps."""
    entity_id = player_id(entity_id)
    now = time.time() if retrieved_at is None else retrieved_at
    data = _state_by_id(states)
    state = data.get(entity_id)
    out = dict(status="unavailable", entity_id=entity_id, retrieved_at=now,
               source="home_assistant_reported_state")
    if not state or state.get("state") in ("unavailable", "unknown", None):
        return out
    attrs = state.get("attributes")
    if not isinstance(attrs,dict):
        attrs = {}
    kept = {key:clean_scalar(attrs[key]) for key in PLAYER_ATTRS
            if key in attrs and key != "group_members"}
    if isinstance(attrs.get("group_members"),list):
        kept["group_members"] = [s for s in attrs["group_members"][:20]
                                 if isinstance(s,str) and PLAYER.fullmatch(s)]
    prefix = entity_id.split(".", 1)[1]
    related = {}
    for domain, suffixes in RELATED.items():
        for suffix in suffixes:
            eid = f"{domain}.{prefix}_{suffix}"
            s = data.get(eid)
            if s is None:
                continue
            v=clean_scalar(s.get("state"))
            attr = s.get("attributes") or {}
            unit = clean_scalar(attr.get("unit_of_measurement")) if isinstance(attr,dict) else None
            related[eid] = dict(state=v, **_timestamps(s))
            if unit is not None:
                related[eid]["unit_of_measurement"] = unit
    out.update(status="reported", attributes=kept, related_entities=related,
               related_mapping="unverified_exact_entity_id_prefix", **_timestamps(state))
    return out


def normalized_origin(url):
    """Canonical HTTP(S) origin. No embedded credentials, paths or query."""
    try:
        if not isinstance(url,str) or len(url)>512 or any(ord(c)<33 or ord(c)>126 for c in url):
            raise ValueError
        u=urlsplit(url)
        if (u.scheme not in ("http","https") or not u.hostname or
                u.username is not None or u.password is not None or
                u.path not in ("","/") or u.query or u.fragment):
            raise ValueError
        port=u.port
        if port is not None and not 1<=port<=65535:
            raise ValueError
        host=u.hostname
        if not re.fullmatch(r"[a-zA-Z0-9.:-]+",host):
            raise ValueError
        host_display="["+host+"]" if ":" in host else host
        default=443 if u.scheme=="https" else 80
        return f"{u.scheme}://{host_display}"+(f":{port}" if port and port!=default else "")
    except (ValueError,TypeError):
        raise ValueError("HA URL must be an HTTP(S) origin without credentials or path") from None


def _private_read(path, limit):
    """Read a regular, user-owned private file; reject symlinks."""
    fd=os.open(path, os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"r",encoding="utf-8") as f:
        info=os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or
                info.st_uid != os.geteuid()):
            raise ValueError("HA config/token file must be a private regular file owned by the server user")
        raw=f.read(limit+1)
        if len(raw)>limit:
            raise ValueError("HA config/token file too large")
        return raw


class HomeAssistant:
    def __init__(self, url, token_file):
        try:
            token=_private_read(token_file,4096).strip()
        except (OSError,UnicodeError):
            raise ValueError("Cannot read HA token file") from None
        self._configure(url,token)

    @classmethod
    def from_token(cls,url,token):
        client=cls.__new__(cls)
        client._configure(url,token)
        return client

    def _configure(self,url,token):
        self.url=normalized_origin(url)
        u=urlsplit(self.url)
        self.scheme,self.host,self.port=u.scheme,u.hostname,u.port or (443 if u.scheme=="https" else 80)
        if not isinstance(token,str) or not re.fullmatch(r"[!-~]{1,4096}",token):
            raise ValueError("Invalid Home Assistant access token")
        self._token=token

    def _states(self):
        # Direct configured-origin request: no redirects and
        # no service calls. HTTPS uses standard certificate verification.
        conn_class = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        conn = conn_class(self.host, self.port, timeout=4)
        try:
            conn.request("GET", "/api/states", headers={"Authorization":"Bearer "+self._token,
                                                       "Accept":"application/json"})
            res=conn.getresponse()
            if res.status != 200:
                raise RuntimeError(f"Home Assistant returned HTTP {res.status}")
            raw=res.read(MAX_STATES_BYTES+1)
            if len(raw)>MAX_STATES_BYTES:
                raise RuntimeError("Home Assistant state response too large")
            data=json.loads(raw)
            if not isinstance(data,list):
                raise RuntimeError("Invalid Home Assistant state response")
            return data
        except (OSError,ValueError,http.client.HTTPException):
            # Never include server response bodies, token or credentials.
            raise RuntimeError("Home Assistant could not be read") from None
        finally:
            conn.close()

    def players(self):
        return list_players(self._states())

    def snapshot(self, entity_id):
        return snapshot(self._states(), entity_id)


class HASettings:
    """Persistent settings managed by the authenticated local dashboard.

    A saved config (including disabled) wins over legacy CLI/environment
    arguments. No settings response ever returns the bearer token.
    """
    def __init__(self,path,legacy_url="",legacy_token_file=None):
        self.path=Path(path)
        self.client=None
        self.source="not_configured"
        self.error=""
        self.revision=0
        try:
            raw=_private_read(self.path,8192)
        except FileNotFoundError:
            if legacy_url or legacy_token_file:
                try:
                    if not legacy_url or not legacy_token_file:
                        raise ValueError("Set both --ha-url and --ha-token-file, or neither")
                    self.client=HomeAssistant(legacy_url,legacy_token_file)
                    self.source="command_line"
                except ValueError:
                    self.source="error"
                    self.error="Legacy HA configuration invalid; replace it in Settings."
            return
        except (OSError,ValueError,UnicodeError):
            self.source="error"
            self.error="Saved HA configuration unreadable; replace it in Settings."
            return
        try:
            data=json.loads(raw)
            if not isinstance(data,dict) or data.get("version")!=1 or type(data.get("enabled")) is not bool:
                raise ValueError
            if data["enabled"]:
                self.client=HomeAssistant.from_token(data.get("url"),data.get("token"))
                self.source="saved"
            else:
                self.source="disabled"
        except (ValueError,TypeError):
            self.source="error"
            self.error="Saved HA configuration invalid; replace it in Settings."

    def status(self):
        client=self.client
        return dict(enabled=client is not None, url=client.url if client else "",
                    has_token=client is not None, source=self.source, error=self.error,
                    revision=self.revision)

    def _write(self,data):
        """Atomic replace; mode 0600 even if the caller's umask is permissive."""
        temp=None
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            fd,temp=tempfile.mkstemp(prefix=".acoustic-ha-",dir=self.path.parent)
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                os.fchmod(f.fileno(),0o600)
                json.dump(data,f,separators=(",",":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp,self.path)
        except OSError:
            raise RuntimeError("Could not save private HA settings on the server") from None
        finally:
            if temp is not None:
                try:os.unlink(temp)
                except FileNotFoundError:pass

    def save(self,url,token):
        origin=normalized_origin(url)
        if token=="":
            if self.client is None or self.client.url!=origin:
                raise ValueError("Enter a new HA token when setting or changing the URL")
            token=self.client._token
        client=HomeAssistant.from_token(origin,token)
        # Test candidate credentials before replacement. Existing connection
        # and file remain unchanged on failure.
        players=client.players()
        self._write(dict(version=1,enabled=True,url=origin,token=token))
        self.client=client
        self.source="saved"
        self.error=""
        self.revision+=1
        return dict(self.status(),player_count=len(players))

    def test(self):
        if self.client is None:
            raise ValueError("Save Home Assistant settings first")
        return dict(self.status(),player_count=len(self.client.players()))

    def disable(self):
        # Persist an explicit disabled state so old CLI flags cannot
        # silently re-enable HA on the next launch.
        self._write(dict(version=1,enabled=False))
        self.client=None
        self.source="disabled"
        self.error=""
        self.revision+=1
        return self.status()
