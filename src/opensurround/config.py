from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import tomllib

@dataclass(frozen=True)
class EndpointConfig:
    name: str
    match_name: str
    source_channels: tuple[int, ...]
    gain_db: float = 0.0
    delay_ms: float = 0.0
    match_client_id: str | None = None

@dataclass(frozen=True)
class Config:
    server_name: str
    host: str
    port: int
    chunk_ms: int
    buffer_lead_ms: int
    auto_trust_unpaired: bool
    persist_pairings: bool
    endpoints: tuple[EndpointConfig, ...]
    strict_client_ids: bool = False


def load_config(path: str | Path) -> Config:
    data = tomllib.loads(Path(path).read_text())
    server = data.get("server", {})
    audio = data.get("audio", {})
    endpoints = []
    for name, cfg in data.get("endpoints", {}).items():
        ch = tuple(int(x) for x in cfg["source_channels"])
        if len(ch) not in (1, 2):
            raise ValueError(f"endpoint {name}: source_channels must contain 1 (mono) or 2 (stereo) channels")
        match_id = str(cfg.get("match_client_id", "")).strip() or None
        match_name = str(cfg.get("match_name", "")).strip()
        if not match_id and not match_name:
            raise ValueError(f"endpoint {name}: match_client_id or match_name required")
        endpoints.append(EndpointConfig(
            name,
            match_name,
            ch,
            gain_db=float(cfg.get("gain_db", 0.0)),
            delay_ms=float(cfg.get("delay_ms", 0.0)),
            match_client_id=match_id,
        ))
    if len(endpoints) < 1:
        raise ValueError("configure at least one endpoint")
    strict = server.get("strict_client_ids", all(ep.match_client_id for ep in endpoints))
    if type(strict) is not bool:
        raise ValueError("strict_client_ids must be boolean")
    if strict and (any(not ep.match_client_id for ep in endpoints) or len({ep.match_client_id for ep in endpoints}) != len(endpoints)):
        raise ValueError("strict_client_ids requires distinct explicit client IDs")
    return Config(
        server_name=str(server.get("name", "OpenSurround PoC")),
        host=str(server.get("host", "0.0.0.0")),
        port=int(server.get("port", 8927)),
        chunk_ms=int(audio.get("chunk_ms", 20)),
        buffer_lead_ms=int(audio.get("buffer_lead_ms", 1000)),
        auto_trust_unpaired=bool(server.get("auto_trust_unpaired", True)),
        persist_pairings=bool(server.get("persist_pairings", False)),
        endpoints=tuple(endpoints),
        strict_client_ids=strict,
    )
