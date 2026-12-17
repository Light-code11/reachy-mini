import asyncio

import numpy as np
import pytest

from greeter import music
from greeter.desk import safe_song_name
from greeter.music import MusicControl, Song, beat_position, move_plan, normalise_bpm


def test_normalise_bpm_folds_half_and_double_time():
    assert normalise_bpm(120) == 120
    assert normalise_bpm(60) == 120
    assert normalise_bpm(172) == 86
    assert normalise_bpm(0) == 114.0


def test_beat_position_segments_every_two_bars():
    song = Song(music.MUSIC_DIR / "x.mp3", bpm=120, first_beat_s=0.5, duration_s=60)
    assert beat_position(0.2, song) is None  # before the first beat: stand still
    seg, into = beat_position(0.5 + 4.0 + 0.25, song)  # 8 beats at 120 BPM = 4 s per segment
    assert seg == 1 and abs(into - 0.25) < 1e-9


def test_move_plan_never_repeats_back_to_back():
    plan = move_plan(50)
    assert len(plan) == 50 and all(a != b for a, b in zip(plan, plan[1:]))
    assert set(plan) <= set(music.SONG_MOVES)


def test_song_names_are_safe():
    assert safe_song_name("My Song (remix).MP3") == "My_Song_remix.mp3"
    assert safe_song_name("../../etc/passwd.mp3") == "passwd.mp3"
    assert safe_song_name("notes.txt") is None


def test_song_path_stays_in_music_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path)
    (tmp_path / "a.mp3").write_bytes(b"x")
    assert music.song_path("a.mp3") == (tmp_path / "a.mp3").resolve()
    assert music.song_path("../a.mp3") == (tmp_path / "a.mp3").resolve()  # only the file name is used
    assert music.song_path("missing.mp3") is None


def _click_track(path, bpm=120.0, seconds=12.0, sr=22050, offset=0.3):
    import soundfile as sf

    y = np.zeros(int(sr * seconds), np.float32)
    click = (np.sin(2 * np.pi * 1000 * np.arange(int(0.03 * sr)) / sr) * np.hanning(int(0.03 * sr))).astype(np.float32)
    t = offset
    while t < seconds - 0.05:
        i = int(t * sr)
        y[i:i + len(click)] += click
        t += 60.0 / bpm
    y += 0.02 * np.random.default_rng(0).standard_normal(len(y)).astype(np.float32)  # real songs are never silent
    sf.write(str(path), y, sr)


def test_analyse_finds_tempo_and_first_beat(tmp_path):
    pytest.importorskip("librosa")
    path = tmp_path / "click.wav"
    _click_track(path, bpm=97.0, seconds=20.0, offset=0.8)
    song = music.analyse(path)
    assert abs(song.bpm - 97) < 0.15  # precise: 0.15 BPM drifts under a quarter beat over 3 minutes
    assert abs(song.first_beat_s - (0.8 % (60 / 97))) < 0.05  # earliest beat in the grid
    samples = music.decode(path, 16000)
    assert samples.dtype == np.float32 and abs(len(samples) / 16000 - 20.0) < 0.1


class FakeDancer:
    def __init__(self): self.played = []; self.stopped = False; self.gate = asyncio.Event()
    async def play(self, path): self.played.append(path.name); await self.gate.wait()
    def stop(self): self.stopped = True; self.gate.set()
    def state(self): return None


async def test_music_control_start_stop_and_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path)
    (tmp_path / "song.mp3").write_bytes(b"x")
    calls = []
    async def run_move(fn): await fn()
    async def tracking(on): calls.append(("track", on))
    async def rest(): calls.append("rest")
    d = FakeDancer()
    mc = MusicControl(d, run_move, lambda: False, lambda on: calls.append(("listen", on)), tracking, rest)
    assert not mc.press({"song": "nope.mp3"})[0]
    assert mc.press({"song": "song.mp3"})[0]
    assert not mc.press({"song": "song.mp3"})[0]  # one song at a time
    await asyncio.sleep(0.01)
    assert d.played == ["song.mp3"] and mc.state()["music"] is not None
    assert mc.press({"stop": True})[0]
    await asyncio.gather(*mc._tasks)
    assert d.stopped and not mc.playing
    assert calls == [("listen", False), ("track", False), "rest", ("track", True), ("listen", True)]


def test_analyse_locks_to_kick_not_offbeat_hihats(tmp_path):
    pytest.importorskip("librosa")
    import soundfile as sf

    sr, bpm, secs, start = 22050, 118.0, 20.0, 0.5
    period = 60 / bpm
    y = np.zeros(int(sr * secs), np.float32)
    t = np.arange(int(0.25 * sr)) / sr
    kick = (np.sin(2 * np.pi * (50 + 90 * np.exp(-t * 30)) * t) * np.exp(-t * 12)).astype(np.float32)
    th = np.arange(int(0.05 * sr)) / sr
    hat = (np.random.default_rng(1).standard_normal(len(th)) * np.exp(-th * 80)).astype(np.float32)  # loud hats
    b = start
    while b < secs - 0.3:
        i, j = int(b * sr), int((b + period / 2) * sr)
        y[i:i + len(kick)] += kick[:len(y) - i]
        y[j:j + len(hat)] += hat[:max(0, len(y) - j)]
        b += period
    sf.write(str(tmp_path / "beat.wav"), y / np.abs(y).max(), sr)
    song = music.analyse(tmp_path / "beat.wav")
    assert abs(song.bpm - bpm) < 0.15
    off = (song.first_beat_s - start) % period
    assert min(off, period - off) < 0.05  # on the kicks, not half a beat out on the hats
