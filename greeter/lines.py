"""Exact lines Reachy speaks, and first-name extraction."""
from __future__ import annotations

FALLBACK_COMPLIMENT = "And can I just say, you're looking great today!"
FRONT_DESK_LINE = "Hmm, I couldn't check you in. Please find a host at the front desk and they'll sort you out!"
QR_PROMPT_LINE = "Hi! If you haven't checked in yet, just show me the QR code on your Luma ticket."

WRONG_CODE_LINE = "Ooh, that's the event link! Open your ticket instead, the one with your name under the QR code."

EXPRESS_OFF_LINE = "Heads up, hosts! The Luma scanner isn't in Express mode, so I can't check people in. Please switch Express on."

_HONORIFICS = {"dr", "mr", "mrs", "ms", "mx", "prof"}


def first_name(full_name: str | None) -> str | None:
    if not full_name or "@" in full_name:
        return None
    tokens = full_name.split()
    if tokens and tokens[0].rstrip(".").lower() in _HONORIFICS:
        tokens = tokens[1:]
    if not tokens:
        return None
    token = tokens[0]
    if token.isascii() and (token.isupper() or token.islower()):
        token = token.capitalize()
    return token


def all_set_line(full_name: str | None) -> str:
    name = first_name(full_name)
    greeting = f"You're all checked in, {name}!" if name else "You're all checked in!"
    return f"{greeting} Take a seat whenever you're ready."


def welcome_back_line(full_name: str | None) -> str:
    name = first_name(full_name)
    greeting = f"Welcome back, {name}!" if name else "Welcome back!"
    return f"{greeting} You've already checked in, so take a seat whenever you're ready."


def welcome_line(full_name: str | None, event_name: str = "Grokbot Community Meetup") -> str:
    name = first_name(full_name)
    greeting = f"Hi {name}! " if name else ""
    return f"{greeting}Welcome to the {event_name}, hosted by MLAI!"
