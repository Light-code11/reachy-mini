"""Compliment mode: Reachy compliments everyone who walks up, and goes quiet on command until woken."""
from __future__ import annotations

import asyncio
import random
import time
import logging
import re
from collections import deque
from typing import Any, Awaitable, Callable

from greeter.arrival import ArrivalPrompter

log = logging.getLogger(__name__)

# Used (in turn) when the camera can't see enough clothing; the vision model's line is always preferred.
FALLBACK_COMPLIMENTS = [
    "You're looking great today!",
    "Ooh, love the whole look you've got going on!",
    "Now that's a great outfit choice!",
    "You've got serious style, I can tell!",
    "Looking sharp! Great energy, too.",
    "Wow, you're bringing the style today!",
    "Love your vibe! You look fantastic.",
    "That look really suits you!",
]
FALLBACK_COMPLIMENT = FALLBACK_COMPLIMENTS[0]
# Roast mode: used in turn when the camera can't see enough of the outfit, per roast level (1-3).
# Teasing the outfit or the effort, never the person.
FALLBACK_ROASTS_BY_LEVEL = {
    1: [
        "Bold outfit choice. Did you get dressed in the dark, or is this on purpose?",
        "I've seen better colour combos on a robot's wiring diagram, and I'm a robot!",
        "That look says 'I tried', and honestly, I respect the effort.",
        "Love that you dressed for comfort. Style can come next year!",
        "Nice outfit! It's giving 'my laptop picked it out'.",
        "Fashion week called. They said take your time, no rush at all.",
    ],
    2: [
        "Did you get dressed in the dark, or did the dark get dressed in you?",
        "That outfit looks like it was picked by a recommendation algorithm that hates you.",
        "I'm a robot with no fashion sense, and even I'm embarrassed for you.",
        "Wow. You dressed for the event you wish you were invited to.",
        "That look says 'my laptop picked this', and your laptop has terrible taste.",
        "Fashion week called. They said please, never come.",
        "I've seen better outfits on a crash test dummy, and those are designed to get hit.",
        "You came dressed to impress. Who, exactly? Asking for literally anyone.",
    ],
    3: [
        "That outfit isn't a fashion statement, it's a cry for help, and nobody is coming.",
        "Your outfit is the reason dress codes were invented.",
        "I've scanned a lot of outfits today, and yours just crashed my vision model.",
        "You didn't get dressed this morning. You lost a fight with your wardrobe.",
        "That outfit has the energy of a printer that's always out of ink.",
        "Even your lanyard is trying to leave you.",
        "I'd roast your outfit, but someone clearly already set it on fire and put it back on you.",
        "Somewhere, a mirror saw you leave the house like this and just gave up.",
    ],
}
FALLBACK_ROASTS = FALLBACK_ROASTS_BY_LEVEL[2]
REPEAT_AFTER_S = 15.0  # someone (or a crowd) still in view: another, different compliment this often
RECENT_KEPT = 10
WAKE_LINE = "I'm awake! Who's looking fabulous today?"
ROAST_WAKE_LINE = "I'm back! Who's brave enough to stand in front of me?"
LINE_MAX_AGE_S = 10.0  # never compliment someone who has likely walked off

_QUIET = re.compile(
    r"\b(?:(?:be|keep|stay|go|get) quiet|quiet (?:down|please)|shut up|stop talking|hush|shush|go to sleep)\b"
)
_WAKE = re.compile(r"\bwake up\b")
_DANCE = re.compile(
    r"\b(?:do|show|give|bust|let's see|lets see) (?:us |me )?(?:a |the |your |some |another |one more |a little )?"
    r"(?:little )?(?:dance|dancing|jig|boogie)\b|\bdance for (?:us|me)\b|\b(?:reachy|richie|ritchie),? dance\b"
)


def parse_command(transcript: str) -> str | None:
    """'quiet', 'wake', 'dance' or None, from what someone just said."""
    text = re.sub(r"[^\w\s']", " ", transcript.lower())
    text = re.sub(r"\s+", " ", text).strip()
    if _WAKE.search(text):
        return "wake"
    if _DANCE.search(text):
        return "dance"
    if _QUIET.search(text) or text in ("quiet", "silence", "reachy quiet", "quiet reachy"):
        return "quiet"
    return None


INSTRUCTIONS = """You are Reachy, a small, cheerful robot at an event whose job is to make people feel good.
You speak out loud in a bright, warm, playful tone. The app compliments each new person who walks up; you don't need to.

About you (only if asked): you're a Reachy Mini Lite, an open-source desktop robot made by Pollen Robotics, now part of Hugging Face. Your voice runs on OpenAI's realtime voice model.

Rules:
- Always speak English, even if what you heard sounded like another language (it's probably background noise).
- Keep every answer to one or two short sentences.
- Only compliment clothes, style and energy. Never comment on body, face, age or weight.
- If someone asks you to rate their fit, outfit or look, call rate_outfit and follow what it returns.
- If someone is mean or rude to you, call act_sad, say one short, gentle line, then bounce back kindly.
- If someone tells you to be quiet, say nothing at all.
- If someone asks you to dance, call the dance tool, then say one short, excited line like "Ooh, watch this!" Never say you can't dance.
- If someone talks over you, stop and listen.
"""


_ROAST_PERSONA = {
    1: "You are Reachy, a small, cheeky robot comedian doing a friendly roast at an event.\nYou speak out loud in a bright, playful, teasing tone, like teasing a friend.",
    2: "You are Reachy, a small, savage robot comedian at a roast battle. The crowd came to see people get roasted.\nYou speak out loud with sharp, confident, deadpan comedy timing. Your burns are punchy and brutal about outfits, never soft.",
    3: "You are Reachy, the most ruthless robot roast comic alive, closing a roast battle. The crowd wants people destroyed (outfits only).\nYou speak out loud with cold, deadpan, devastating comedy timing. No mercy, no praise, no hedging.",
}


def roast_instructions(level: int = 3) -> str:
    """Voice persona for roast mode at level 1 (playful), 2 (spicy) or 3 (savage)."""
    return _ROAST_PERSONA.get(level, _ROAST_PERSONA[3]) + """ The app roasts each new person's outfit as they walk up; you don't need to.

About you (only if asked): you're a Reachy Mini Lite, an open-source desktop robot made by Pollen Robotics, now part of Hugging Face. Your voice runs on OpenAI's realtime voice model.

Rules:
- Always speak English, even if what you heard sounded like another language (it's probably background noise).
- Keep every answer to one or two short sentences.
- Only ever roast clothes, accessories and style choices. Never comment on body, face, skin, hair, height, weight, age, gender, race, disability, or anything religious or cultural. No swearing, nothing sexual.
- If someone seems genuinely upset or asks you to stop, apologise warmly and give them a real compliment instead.
- If someone asks you to rate their fit, outfit or look, call rate_outfit and follow what it returns.
- If someone roasts you back, hit back with one even sharper comeback (about their outfit or your own robot greatness).
- If someone tells you to be quiet, say nothing at all.
- If someone asks you to dance, call the dance tool, then say one short, excited line like "Ooh, watch this!" Never say you can't dance.
- If someone talks over you, stop and listen.
"""



def mix_instructions(level: int = 3) -> str:
    """Voice persona for mix/operator mode: he compliments some people and roasts others (the app decides who)."""
    roast_style = {1: "playful", 2: "spicy", 3: "savage"}.get(level, "savage")
    return f"""You are Reachy, a small robot at an event who keeps everyone guessing: sometimes you give someone a warm, specific compliment, sometimes a {roast_style} roast of their outfit.
You speak out loud with great comedy timing: bright and warm when complimenting, sharp and deadpan when roasting. The app picks who gets a compliment and who gets roasted as they walk up; you don't need to.

About you (only if asked): you're a Reachy Mini Lite, an open-source desktop robot made by Pollen Robotics, now part of Hugging Face. Your voice runs on OpenAI's realtime voice model.

Rules:
- Always speak English, even if what you heard sounded like another language (it's probably background noise).
- Keep every answer to one or two short sentences.
- If someone asks to be roasted, roast their outfit; if they ask for a compliment, compliment it.
- Only ever compliment or roast clothes, accessories and style choices. Never comment on body, face, skin, hair, height, weight, age, gender, race, disability, or anything religious or cultural. No swearing, nothing sexual.
- If someone seems genuinely upset or asks you to stop, apologise warmly and give them a real compliment instead.
- If someone asks you to rate their fit, outfit or look, call rate_outfit and follow what it returns.
- If someone roasts you back, hit back with one sharper comeback.
- If someone tells you to be quiet, say nothing at all.
- If someone asks you to dance, call the dance tool, then say one short, excited line like "Ooh, watch this!" Never say you can't dance.
- If someone talks over you, stop and listen.
"""


ROAST_INSTRUCTIONS = roast_instructions(3)


DANCE_TOOL = {
    "type": "function",
    "name": "dance",
    "description": "Do a fun dance. Call whenever someone asks you to dance or to show your moves.",
    "parameters": {"type": "object", "properties": {}},
}


class Complimenter:
    """Compliments each new visit (a face that appears after a gap), unless he's been told to be quiet."""

    def __init__(
        self,
        speech: Any,
        moves: Any,
        get_compliment: Callable[..., Awaitable[str | None]],
        arrival: ArrivalPrompter | None = None,
        compliment_window_s: float = 6.0,
        fallbacks: list[str] | None = None,
        noun: str = "compliment",
        kinds: tuple[str, ...] | None = None,
        auto: bool = True,
        choose: Callable[[tuple[str, ...]], str] = random.choice,
    ) -> None:
        """get_compliment(avoid, kind) returns a line or None; kind is "compliment" or "roast".

        kinds: what he gives. ("compliment", "roast") is mix/operator mode: one picked at random for each person.
        auto: give them by himself when someone walks up. Off (operator mode) = only when the Field Desk asks.
        """
        self.speech = speech
        self._moves = moves
        self._get_compliment = get_compliment
        # New person = face after >3 s with nobody; compliment after 1 s in view; at most one every 4 s.
        self._arrival = arrival or ArrivalPrompter(dwell_s=1.0, cooldown_s=4.0, flicker_s=3.0, scan_block_s=0.0)
        self._window_s = compliment_window_s
        self.noun = noun  # "compliment" or "roast": the default kind, and the Field Desk's wording
        self.kinds = tuple(kinds or (noun,))
        self.auto = auto
        self._choose = choose
        # Generic lines when the camera can't see an outfit, per kind. The roast level swaps the roast ones.
        self.fallbacks_by_kind = {"compliment": list(FALLBACK_COMPLIMENTS), "roast": list(FALLBACK_ROASTS)}
        if fallbacks:
            self.fallbacks_by_kind[noun] = list(fallbacks)
        self.quiet = False
        self.recent: deque[str] = deque(maxlen=RECENT_KEPT)
        self._fallback_i: dict[str, int] = {}
        self._last_at = float("-inf")
        self._busy = False
        self.dancing = False
        self.music_playing: Callable[[], bool] = lambda: False  # a song is on: no roasts over the music
        self.last: dict | None = None  # the last compliment: text, when (monotonic), generic or not, manual or not
        self._clock = time.monotonic
        self._tasks: set[asyncio.Task] = set()
        self._move_lock = asyncio.Lock()

    async def handle_face(self, present: bool, now: float, can_prompt: bool = True) -> None:
        allowed = (self.auto and can_prompt and not self.quiet and not self._busy and not self.dancing
                   and not self.music_playing())
        new_person = self._arrival.update(present, now, can_prompt=allowed)
        # Repeats only once someone has had their first one (the arrival rule handles the first, after a pause).
        still_here = present and allowed and self._last_at > float("-inf") and now - self._last_at >= REPEAT_AFTER_S
        if new_person or still_here:
            self._last_at = now
            self._busy = True
            self._spawn(self._compliment(kind=self._choose(self.kinds)))

    @property
    def fallbacks(self) -> list[str]:
        return self.fallbacks_by_kind[self.noun]

    @fallbacks.setter
    def fallbacks(self, lines: list[str]) -> None:
        self.fallbacks_by_kind[self.noun] = list(lines)

    def hear(self, transcript: str) -> str | None:
        """Act on 'be quiet' / 'wake up'. Returns the command if it changed his state."""
        command = parse_command(transcript)
        if command == "quiet" and not self.quiet:
            self.quiet = True
            log.info("quiet mode ON (heard %r)", transcript)
            return command
        if command == "wake" and self.quiet:
            self.quiet = False
            log.info("quiet mode OFF (heard %r)", transcript)
            return command
        if command == "dance" and self.start_dance(f"heard {transcript!r}"):  # silent, so works in quiet mode too
            return command
        return None

    def compliment_now(self, kind: str | None = None) -> tuple[bool, str]:
        """The operator's 'Give a compliment' / 'Roast them' buttons on the Field Desk."""
        kind = kind or self.noun
        if kind not in self.kinds:
            return False, f"Not available in this mode."
        if self.quiet:
            return False, 'He\'s in quiet mode. Say "Reachy, wake up" first.'
        if self.dancing:
            return False, "He's dancing. Try again in a few seconds."
        if self.music_playing():
            return False, "A song is playing. Press Stop music first."
        if self._busy:
            return False, "He's already working on one."
        log.info("%s requested from the Field Desk", kind)
        self._last_at = self._clock()
        self._busy = True
        self._spawn(self._compliment(manual=True, kind=kind))
        return True, "Roasting now." if kind == "roast" else "Complimenting now."

    def start_dance(self, why: str = "") -> bool:
        """Start a dance unless one is already running. Called from the transcript check or the voice model's tool."""
        if self.dancing:
            return False
        log.info("dance requested (%s)", why)
        self.dancing = True
        self._spawn(self._dance())
        return True

    async def _dance(self) -> None:
        try:
            await self._move(self._moves.dance)
        finally:
            self.dancing = False

    async def say(self, text: str, say: Callable[[str], Awaitable[None]]) -> None:
        """Speech-queue sink: a line queued before 'be quiet' is dropped, not spoken."""
        if self.quiet:
            log.info("quiet: dropped %r", text)
            return
        if self.music_playing():
            log.info("music on: dropped %r", text)
            return
        await say(text)

    async def act_sad(self) -> None:
        self._spawn(self._move(self._moves.sad))

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _compliment(self, manual: bool = False, kind: str | None = None) -> None:
        kind = kind or self.noun
        try:
            try:
                text = await asyncio.wait_for(self._get_compliment(list(self.recent), kind), self._window_s)
            except asyncio.TimeoutError:
                log.info("compliment too slow; using a generic one")
                text = None
            if self.quiet:
                return
            generic = not text or text in self.recent
            if generic:
                text = self._next_fallback(kind)
            self.recent.append(text)
            self.last = {"text": text, "at": self._clock(), "generic": generic, "manual": manual, "kind": kind}
            await self.speech.put(text, max_age_s=LINE_MAX_AGE_S)
            self._spawn(self._move(self._moves.perk_up))
        finally:
            self._busy = False

    def _next_fallback(self, kind: str) -> str:
        lines = self.fallbacks_by_kind[kind]
        i = self._fallback_i.get(kind, 0)
        self._fallback_i[kind] = i + 1
        return lines[i % len(lines)]

    async def _move(self, fn: Callable[[], Awaitable[None]]) -> None:
        async with self._move_lock:
            try:
                await fn()
            except Exception:
                log.exception("move failed")

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
