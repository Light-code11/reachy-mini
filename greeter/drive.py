"""Operator driving from the Field Desk: look around, turn his body, and do small gestures by hand.

While the operator drives, Reachy stops following faces (and the phone lock stands down). After DRIVE_IDLE_S with
no button pressed, or when the operator presses "Hand back", he goes back to following faces on his own.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

import numpy as np

log = logging.getLogger(__name__)

HEAD_STEP_DEG = 12.0    # one press of left/right
PITCH_STEP_DEG = 8.0    # one press of up/down
BODY_STEP_DEG = 30.0    # one press of turn body
MAX_HEAD_DEG = 40.0     # head yaw relative to his body
MAX_PITCH_DEG = 25.0    # positive = looking down
MAX_BODY_DEG = 160.0
DRIVE_IDLE_S = 20.0     # no press for this long: hand control back to Reachy
MOVE_S = 0.35

MOVES = ("left", "right", "up", "down", "center", "body_left", "body_right", "nod", "shake", "wiggle", "release")


def plan(move: str, yaw: float, pitch: float, body: float) -> tuple[float, float, float]:
    """New (head yaw, head pitch, body yaw) in degrees for one press. Head yaw is in the room's frame.

    Reachy's yaw is positive to his left (the operator's right when facing him), so "left" here means his left as
    seen on the camera, i.e. the camera picture pans left.
    """
    if move == "left":
        yaw += HEAD_STEP_DEG
    elif move == "right":
        yaw -= HEAD_STEP_DEG
    elif move == "up":
        pitch -= PITCH_STEP_DEG
    elif move == "down":
        pitch += PITCH_STEP_DEG
    elif move == "center":
        yaw, pitch = body, 0.0
    elif move in ("body_left", "body_right"):
        delta = BODY_STEP_DEG if move == "body_left" else -BODY_STEP_DEG
        new_body = max(-MAX_BODY_DEG, min(MAX_BODY_DEG, body + delta))
        yaw += new_body - body  # the head turns with the body
        body = new_body
    yaw = max(body - MAX_HEAD_DEG, min(body + MAX_HEAD_DEG, yaw))
    pitch = max(-MAX_PITCH_DEG, min(MAX_PITCH_DEG, pitch))
    return yaw, pitch, body


class Drive:
    """Field Desk movement buttons. `press(body)` is the action handler; `run()` hands control back when idle."""

    def __init__(
        self,
        goto: Callable[..., None],                       # Moves._goto: blocking goto_target with one retry
        set_tracking: Callable[[bool], Awaitable[None]],
        read_pose: Callable[[], tuple[float, float, float]],  # (head yaw, head pitch, body yaw) in degrees, now
        busy: Callable[[], bool] = lambda: False,       # another move (welcome, dance) is running
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._goto, self._set_tracking, self._read_pose = goto, set_tracking, read_pose
        self._busy, self._clock = busy, clock
        self.active = False
        self._yaw = self._pitch = self._body = 0.0
        self._last_press = -float("inf")
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    def press(self, body: dict) -> tuple[bool, str]:
        move = str(body.get("move", ""))
        if move not in MOVES:
            return False, "Unknown move."
        if move == "release":
            if not self.active:
                return True, "He's already following faces."
            self._spawn(self.release())
            return True, "Handed back: he's following faces again."
        if self._busy():
            return False, "He's in the middle of another move. Try again in a second."
        self._last_press = self._clock()
        self._spawn(self._do(move))
        return True, "You're driving. He follows faces again after %d s with no press." % DRIVE_IDLE_S

    def state(self) -> dict:
        if not self.active:
            return {"drive": None}
        left = max(0, round(DRIVE_IDLE_S - (self._clock() - self._last_press)))
        return {"drive": {"head": round(self._yaw - self._body), "pitch": round(self._pitch), "body": round(self._body),
                          "auto_in_s": left}}

    async def _do(self, move: str) -> None:
        async with self._lock:  # presses queue up; each move finishes before the next starts
            # Every press: a welcome or dance in between switches face tracking back on when it ends.
            await self._set_tracking(False)
            if not self.active:
                try:
                    self._yaw, self._pitch, self._body = await asyncio.to_thread(self._read_pose)
                except Exception:
                    log.exception("drive: couldn't read his pose; starting from straight ahead")
                    self._yaw = self._pitch = self._body = 0.0
                self.active = True
                log.info("drive: operator took control")
            if move in ("nod", "shake", "wiggle"):
                await self._gesture(move)
                return
            self._yaw, self._pitch, self._body = plan(move, self._yaw, self._pitch, self._body)
            log.info("drive: %s -> head %.0f, pitch %.0f, body %.0f", move, self._yaw, self._pitch, self._body)
            await self._go(MOVE_S if not move.startswith("body") else 0.7)

    async def _go(self, duration: float, yaw: float | None = None, pitch: float | None = None,
                  roll: float = 0.0, antennas: list[float] | None = None) -> None:
        from reachy_mini.utils import create_head_pose

        head = create_head_pose(pitch=self._pitch if pitch is None else pitch, roll=roll,
                                yaw=self._yaw if yaw is None else yaw, degrees=True)
        kwargs: dict[str, Any] = dict(head=head, body_yaw=float(np.deg2rad(self._body)), duration=duration)
        if antennas is not None:
            kwargs["antennas"] = antennas
        await asyncio.to_thread(self._goto, **kwargs)

    async def _gesture(self, kind: str) -> None:
        log.info("drive: %s", kind)
        if kind == "nod":
            for p in (self._pitch + 12, self._pitch - 6, self._pitch + 10):
                await self._go(0.25, pitch=p)
        elif kind == "shake":
            for y in (self._yaw + 15, self._yaw - 15, self._yaw + 10, self._yaw - 10):
                await self._go(0.22, yaw=y)
        else:  # wiggle antennas
            for a in (40, -10, 40, 0):
                await self._go(0.2, antennas=list(np.deg2rad([a, -a])))
        await self._go(0.3)

    async def release(self) -> None:
        async with self._lock:
            if not self.active:
                return
            self.active = False
            await self._set_tracking(True)
            log.info("drive: handed back to face following")

    async def run(self, every_s: float = 1.0) -> None:
        while True:
            await asyncio.sleep(every_s)
            if self.active and self._clock() - self._last_press >= DRIVE_IDLE_S:
                log.info("drive: idle %.0f s", DRIVE_IDLE_S)
                await self.release()

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def read_pose(mini: Any) -> tuple[float, float, float]:
    """(head yaw, head pitch, body yaw) in degrees, as goto_target takes them."""
    from greeter.phone import head_yaw_pitch

    yaw, pitch = head_yaw_pitch(mini)
    body = 0.0
    try:
        head_joints, _ = mini.get_current_joint_positions()
        body = float(np.rad2deg(head_joints[0]))
    except Exception:
        log.warning("drive: couldn't read body yaw; assuming straight ahead")
    return yaw, pitch, body
