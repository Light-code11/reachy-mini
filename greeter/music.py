"""Dance to a song: play an MP3 through Reachy's speaker and move on the beat.

librosa finds the tempo and where the first beat falls; ffmpeg decodes the song for his speaker. Moves come from
Pollen's dance library, which times every move in beats, so setting each move's BPM to the song's puts it on the beat.
He changes move every BARS_PER_MOVE bars. Songs live in data/music/ (uploaded from the Field Desk).
"""
from __future__ import annotations

import asyncio
import logging
import random
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

log = logging.getLogger(__name__)

MUSIC_DIR = Path(__file__).resolve().parent.parent / "data" / "music"
BARS_PER_MOVE = 2         # 8 beats per move, then the next one
CONTROL_HZ = 50
AHEAD_S = 0.6             # keep this much audio queued in the player (stop is quick, no gaps)
CHUNK_S = 0.2
OUTPUT_LATENCY_S = 0.12   # speaker lag behind push_audio_sample; tune by ear (REACHY_MUSIC_LATENCY in .env)
DANCE_SPEED = 0.5         # moves per beat: 0.5 = half-time (one nod every 2 beats); 1.0 = every beat (frantic)
VOLUME = 0.8              # songs are mastered loud; leave headroom on his small speaker
# Moves that read well on the beat and stay gentle on the neck (no spins or stumbles).
SONG_MOVES = ("simple_nod", "head_tilt_roll", "side_to_side_sway", "headbanger_combo", "yeah_nod", "uh_huh_tilt",
              "chin_lead", "groovy_sway_and_roll", "chicken_peck", "pendulum_swing", "side_glance_flick", "grid_snap")


@dataclass(frozen=True)
class Song:
    path: Path
    bpm: float
    first_beat_s: float
    duration_s: float

    @property
    def title(self) -> str:
        return self.path.stem.replace("_", " ")


def normalise_bpm(bpm: float) -> float:
    """Fold the tempo into 75-150 BPM: half- or double-time guesses make him move too slowly or frantically."""
    if bpm <= 0:
        return 114.0
    while bpm < 75:
        bpm *= 2
    while bpm > 150:
        bpm /= 2
    return bpm


def refine_grid(envelope: np.ndarray, frame_s: float, rough_bpm: float, span: float = 0.06,
                step_bpm: float = 0.02) -> tuple[float, float]:
    """(BPM, first beat in s): the evenly spaced beat grid that best lines up with the song's onset strength.

    The tracker's tempo is coarse (a few BPM off), which drifts him off the beat within a minute. This searches
    tempos within +-span of it in fine steps, and every phase, scoring each grid by the onset strength it lands on.
    """
    rough = normalise_bpm(rough_bpm)
    env = np.asarray(envelope, dtype=float)
    env = env - np.median(env)
    n = len(env)
    best = (-np.inf, rough, 0.0)
    tempos = np.arange(rough * (1 - span), rough * (1 + span), step_bpm) if span > 0 else np.array([rough])
    for bpm in tempos:
        period = 60.0 / bpm / frame_s  # in frames
        n_beats = int((n - 1) // period)
        if n_beats < 4:
            continue
        phases = np.arange(0, period, 1.0)
        pos = phases[:, None] + period * np.arange(n_beats)[None, :]
        lo = np.floor(pos).astype(int)
        hi = np.minimum(lo + 1, n - 1)
        frac = pos - lo
        score = ((1 - frac) * env[lo] + frac * env[hi]).sum(axis=1)
        i = int(np.argmax(score))
        if score[i] > best[0]:
            best = (score[i], float(bpm), float(phases[i] * frame_s))
    _, bpm, first = best
    return normalise_bpm(bpm), first


def analyse(path: Path) -> Song:
    """Tempo and first beat (a few seconds for a 3-minute song)."""
    import librosa

    y, sr = librosa.load(str(path), sr=22050, mono=True)
    hop = 256  # ~12 ms resolution for the fine search
    onsets = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    tempo, _ = librosa.beat.beat_track(onset_envelope=onsets, sr=sr, hop_length=hop)
    raw = float(np.atleast_1d(tempo)[0])
    # Lock the phase to the kick drum and bass (below ~200 Hz), not the hi-hats, which often sit on the off-beat.
    low = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmax=200, n_mels=32)
    bpm, first = refine_grid(onsets, hop / sr, raw)          # tempo (and a phase) from every hit
    power = np.abs(librosa.stft(y, n_fft=2048)) ** 2
    bass_share = float(power[librosa.fft_frequencies(sr=sr, n_fft=2048) < 200].sum() / (power.sum() or 1.0))
    if bass_share > 0.05:  # the song has a kick/bass: take the phase from there instead
        _, first = refine_grid(low, hop / sr, bpm, span=0.0)
    song = Song(path, bpm, first, len(y) / sr)
    log.info("music: %s: %.2f BPM (rough %.1f), first beat %.3f s (%s), %.0f s long",
             path.name, bpm, raw, first, "bass" if bass_share > 0.05 else "all hits", song.duration_s)
    return song


def decode(path: Path, rate: int) -> np.ndarray:
    """Mono float32 samples at the speaker's rate."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(rate), "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(out, dtype=np.float32) * VOLUME


def move_plan(n_segments: int, rng: random.Random | None = None) -> list[str]:
    """Which move for each 8-beat segment: shuffled, never the same twice in a row."""
    rng = rng or random.Random()
    plan: list[str] = []
    for _ in range(n_segments):
        plan.append(rng.choice([m for m in SONG_MOVES if not plan or m != plan[-1]]))
    return plan


def beat_position(t: float, song: Song) -> tuple[int, float] | None:
    """For song time t: (segment index, seconds into that segment), or None before the first beat."""
    since = t - song.first_beat_s
    if since < 0:
        return None
    segment_s = BARS_PER_MOVE * 4 * 60.0 / song.bpm
    return int(since // segment_s), since % segment_s


class SongDancer:
    """Plays one song at a time and dances to it. `play()` runs until the song ends or `stop()`."""

    def __init__(self, mini: Any, latency_s: float = OUTPUT_LATENCY_S, speed: float = DANCE_SPEED) -> None:
        self._mini = mini
        self._latency = latency_s
        self._speed = speed
        self._stop = asyncio.Event()
        self.song: Song | None = None
        self.started_at: float | None = None

    def stop(self) -> None:
        self._stop.set()

    def state(self) -> dict | None:
        if self.song is None:
            return None
        pos = time.monotonic() - self.started_at if self.started_at else 0.0
        return {"title": self.song.title, "bpm": round(self.song.bpm), "at_s": round(max(0.0, pos)),
                "length_s": round(self.song.duration_s)}

    async def play(self, path: Path) -> None:
        from reachy_mini_dances_library import DanceMove

        self._stop.clear()
        song = await asyncio.to_thread(analyse, path)
        rate = self._mini.media.get_output_audio_samplerate()
        audio = await asyncio.to_thread(decode, path, rate)
        if self._stop.is_set():
            return
        segment_s = BARS_PER_MOVE * 4 * 60.0 / song.bpm
        plan = move_plan(int(song.duration_s // segment_s) + 2)
        moves: dict[int, Any] = {}
        self.song = song
        try:
            self._mini.media.start_playing()
        except Exception:
            log.debug("start_playing failed (already playing?)", exc_info=True)
        chunk = int(rate * CHUNK_S)
        pushed = 0
        t0 = time.monotonic() + self._latency  # when sample 0 comes out of the speaker
        self.started_at = t0
        log.info("music: playing %s", path.name)
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                t = now - t0
                # Keep the speaker fed a little ahead of what's playing.
                while pushed < len(audio) and pushed / rate < t + AHEAD_S:
                    self._mini.media.push_audio_sample(np.ascontiguousarray(audio[pushed:pushed + chunk]))
                    pushed += chunk
                if t >= song.duration_s:
                    break
                pos = beat_position(t, song)
                if pos is not None:
                    seg, into = pos
                    if seg not in moves:
                        moves[seg] = DanceMove(plan[seg % len(plan)])
                        # The library times moves in beats: this puts them on ours, at half-time by default.
                        moves[seg].default_bpm = song.bpm * self._speed
                        log.info("music: bar %d: %s", seg * BARS_PER_MOVE + 1, plan[seg % len(plan)])
                    head, antennas, _ = moves[seg].evaluate(into)
                    self._mini.set_target(head=head, antennas=antennas)
                await asyncio.sleep(1.0 / CONTROL_HZ)
        finally:
            if self._stop.is_set():
                try:
                    self._mini.media.audio.clear_player()  # cut the queued music straight away
                except Exception:
                    log.debug("clear_player unavailable", exc_info=True)
            log.info("music: %s %s", "stopped" if self._stop.is_set() else "finished", path.name)
            self.song = None
            self.started_at = None


def song_path(name: str) -> Path | None:
    """A song in MUSIC_DIR by file name only (no paths from outside it)."""
    p = (MUSIC_DIR / Path(name).name).resolve()
    if p.parent != MUSIC_DIR.resolve() or not p.is_file():
        return None
    return p


class MusicControl:
    """Field Desk "music" action: {"song": "<file name in data/music>"} starts it, {"stop": true} stops it."""

    def __init__(self, dancer: SongDancer, run_move: Callable[[Callable[[], Any]], Any], busy: Callable[[], bool],
                 set_listening: Callable[[bool], None], set_tracking: Callable[[bool], Any],
                 rest: Callable[[], Any]) -> None:
        self.dancer = dancer
        self._run_move, self._busy = run_move, busy  # run_move: the mode's one-move-at-a-time runner
        self._set_listening, self._set_tracking, self._rest = set_listening, set_tracking, rest
        self.playing = False
        self._tasks: set[asyncio.Task] = set()

    def press(self, body: dict) -> tuple[bool, str]:
        if body.get("stop"):
            if not self.playing:
                return True, "No music playing."
            self.dancer.stop()
            return True, "Stopping the music."
        path = song_path(str(body.get("song", "")))
        if path is None:
            return False, "Song not found. Upload it again."
        if self.playing:
            return False, "A song is already playing. Press Stop music first."
        if self._busy():
            return False, "He's in the middle of another move. Try again in a second."
        self.playing = True
        task = asyncio.ensure_future(self._run_move(lambda: self._dance(path)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True, f"Listening for the beat in {path.stem}… (a few seconds)"

    async def _dance(self, path: Path) -> None:
        self._set_listening(False)  # don't chat over the music
        await self._set_tracking(False)
        try:
            await self.dancer.play(path)
        except Exception:
            log.exception("music: couldn't play %s", path.name)
        finally:
            self.playing = False
            try:
                await self._rest()
            finally:
                await self._set_tracking(True)
                self._set_listening(True)

    def state(self) -> dict:
        s = self.dancer.state()
        if s is None and self.playing:
            s = {"title": "", "bpm": None, "at_s": 0, "length_s": None}  # still finding the beat
        return {"music": s}
