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


@dataclass(frozen=True)
class PipelineTuning:
    """Isolated protocol benchmark knobs, not persistent production settings."""
    producer_buffer_ms: int = 500
    producer_prefill_ms: int = 250
    send_ahead_ms: int = 1000
    catchup_burst: int = 4
    injected_delay_ms: int = 0
    injected_delay_chunk: int = 3
    experimental_low_latency: bool = False
    minimum_lead_ms: int = 50
    pcm_chunk_ms: int = 20
    sdk_warmup: bool = False
    realtime_capture: bool = False

    def __post_init__(self):
        if any(type(x) is not int for x in (self.producer_buffer_ms,self.producer_prefill_ms,self.send_ahead_ms,self.catchup_burst)):
            raise ValueError("Pipeline tuning requires integer values")
        if not 40 <= self.producer_buffer_ms <= 4000 or self.producer_buffer_ms % 20:
            raise ValueError("Producer buffer must be 40–4000 ms in steps of 20 ms")
        # Preserve the original 250 ms prefill (rounded up to 260 ms).
        if not 20 <= self.producer_prefill_ms <= self.producer_buffer_ms:
            raise ValueError("Producer prefill must be between 20 ms and buffer capacity")
        if any(type(x) is not bool for x in (self.experimental_low_latency,self.sdk_warmup,self.realtime_capture)):
            raise ValueError("Experimental flags must be boolean")
        if type(self.minimum_lead_ms) is not int or type(self.pcm_chunk_ms) is not int:
            raise ValueError("Timing settings must be integers")
        if self.experimental_low_latency:
            if self.minimum_lead_ms not in (5,10,20,50) or self.pcm_chunk_ms not in (5,10,15,20,25,40):
                raise ValueError("Unsupported experimental timing settings")
            if not 20<=self.send_ahead_ms<=3000 or self.send_ahead_ms%5 or self.send_ahead_ms<=self.minimum_lead_ms:
                raise ValueError("Experimental lead must exceed reserve and be 20–3000 ms in 5 ms steps")
        elif (self.minimum_lead_ms!=50 or self.pcm_chunk_ms!=20 or self.sdk_warmup or self.realtime_capture or not 100<=self.send_ahead_ms<=3000 or self.send_ahead_ms%20):
            raise ValueError("Standard mode requires 100–3000 ms lead in 20 ms steps; experimental controls require opt-in")
        if type(self.injected_delay_ms) is not int or self.injected_delay_ms not in (0,20,50,100,250,500,1000):
            raise ValueError("Invalid injected delay")
        if type(self.injected_delay_chunk) is not int or not 1<=self.injected_delay_chunk<=179999:
            raise ValueError("Invalid injected delay chunk")
        if not 1 <= self.catchup_burst <= 16:
            raise ValueError("Catch-up burst must be 1–16 chunks")
