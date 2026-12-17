"""Runtime settings, read from the environment (.env)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    openai_api_key: str
    realtime_model: str = "gpt-realtime"
    voice: str = "marin"
    compliment_model: str = "gpt-4.1-mini"
    roast_model: str = "gpt-4.1"  # roast mode: funnier than mini, still ~2 s
    server_port: int = 8765
    daemon_url: str = "http://127.0.0.1:8000"
    event_url: str = ""  # the event's public Luma page; empty = name only
    event_name: str = "Grokbot Community Meetup"  # spoken: "Welcome to the {event_name}, hosted by MLAI!"
    transcript_port: int = 8780  # translator mode: live transcript page at http://127.0.0.1:8780
    view_port: int = 8781  # camera view for the Field Desk at http://127.0.0.1:8781/camera.mjpg
    roast_level: int = 3  # roast mode: 1 playful, 2 spicy, 3 savage (also changeable on the Field Desk)
    mode: str = "greeter"  # or "translator", "compliment", "roast", "mix", "operator"
    music_latency_s: float = 0.12  # dance to a song: how far his speaker lags; raise if moves are early
    music_speed: float = 0.5  # dance to a song: moves per beat (0.5 half-time, 1.0 every beat)


MODES = ("greeter", "translator", "compliment", "roast", "mix", "operator")

_OPTIONAL = {
    "REALTIME_MODEL": ("realtime_model", str),
    "REALTIME_VOICE": ("voice", str),
    "COMPLIMENT_MODEL": ("compliment_model", str),
    "ROAST_MODEL": ("roast_model", str),
    "GREETER_PORT": ("server_port", int),
    "DAEMON_URL": ("daemon_url", str),
    "EVENT_URL": ("event_url", str),
    "EVENT_NAME": ("event_name", str),
    "REACHY_MODE": ("mode", lambda v: v.lower()),
    "TRANSCRIPT_PORT": ("transcript_port", int),
    "VIEW_PORT": ("view_port", int),
    "REACHY_MUSIC_LATENCY": ("music_latency_s", float),
    "REACHY_MUSIC_SPEED": ("music_speed", lambda v: min(1.0, max(0.25, float(v)))),
    "ROAST_LEVEL": ("roast_level", lambda v: min(3, max(1, int(v)))),
}


def load_settings(env: Mapping[str, str]) -> Settings:
    key = (env.get("OPENAI_API_KEY") or "").strip()
    if not key:
        raise ValueError("OPENAI_API_KEY is not set")
    overrides = {
        field: cast(env[name].strip())
        for name, (field, cast) in _OPTIONAL.items()
        if (env.get(name) or "").strip()
    }
    if overrides.get("mode", "greeter") not in MODES:
        raise ValueError(f"REACHY_MODE must be one of {', '.join(MODES)}")
    return Settings(openai_api_key=key, **overrides)
