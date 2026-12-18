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


class HomeAssistant:
    def __init__(self, url, token_file):
        try:
            u = urlsplit(url)
            if (u.scheme not in ("http", "https") or not u.hostname or
                    u.username is not None or u.password is not None or
                    u.path not in ("", "/") or u.query or u.fragment):
                raise ValueError
            self.scheme, self.host = u.scheme, u.hostname
            self.port = u.port or (443 if u.scheme == "https" else 80)
        except (ValueError, TypeError):
            raise ValueError("HA URL must be an HTTP(S) origin without credentials or path") from None
        try:
            with open(token_file, encoding="utf-8") as f:
                if os.fstat(f.fileno()).st_mode & 0o077:
                    raise ValueError("HA token file must not be readable by group or others")
                token = f.read(4097).strip()
            if not token or len(token)>4096 or any(c.isspace() for c in token):
                raise ValueError("Invalid HA token file")
        except OSError:
            raise ValueError("Cannot read HA token file") from None
        self._token = token

    def _states(self):
        # Direct fixed-origin request: no redirects, no browser-chosen URL and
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
