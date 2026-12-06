"""What Reachy sees, for the Field Desk: a live camera stream with face and phone boxes, and a short status.

Served at http://127.0.0.1:8781 while Reachy's app runs (any mode):
  /camera.mjpg   the camera with boxes drawn on (MJPEG, shown in an <img>)
  /vision        JSON: faces in view, whether he's looking at someone, phone lock, last scan, last compliment
  /action/<name> POST (JSON only): operator buttons, e.g. "compliment" in compliment mode

Frames stay in memory and only go to this Mac (127.0.0.1). Nothing is saved.
The camera and face detector only run while the page is open, so this costs nothing otherwise.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import numpy as np
from aiohttp import web

log = logging.getLogger(__name__)

STREAM_W = 960            # stream width in pixels (the camera is 1920 wide)
DIM_BELOW, TARGET_MEAN, MAX_GAIN = 70.0, 100.0, 4.0  # brighten a dark picture for the page, up to 4x
FPS = 6
IDLE_AFTER_S = 5.0        # stop grabbing frames this long after the last viewer goes
CENTRE_X, CENTRE_Y = 0.18, 0.25   # a face this close to the middle (share of width/height) = looking at it
ALLOWED_ORIGINS = {"http://127.0.0.1:8790", "http://localhost:8790"}

ORANGE, GREY, GREEN, WHITE, AMBER = (53, 103, 217), (170, 170, 170), (92, 160, 77), (255, 255, 255), (0, 176, 245)  # BGR

SCAN_WORDS = {
    "success": "checked in", "already": "already checked in", "failure": "not found",
    "wrong_code": "not a ticket for this event", "express_off": "scanner not in Express mode",
}


@dataclass(frozen=True)
class Seen:
    faces: Sequence[tuple[float, float, float, float]]  # x, y, w, h in frame pixels
    width: int
    height: int


def looking(seen: Seen | None) -> str:
    """'at_someone' if the biggest face is near the middle of his view, 'sees_someone', or 'nobody'."""
    if seen is None or not seen.faces:
        return "nobody"
    x, y, w, h = max(seen.faces, key=lambda b: b[2] * b[3])
    dx = abs(x + w / 2 - seen.width / 2) / seen.width
    dy = abs(y + h / 2 - seen.height / 2) / seen.height
    return "at_someone" if dx <= CENTRE_X and dy <= CENTRE_Y else "sees_someone"


def draw(frame: np.ndarray, seen: Seen, phone: Any = None, phone_locked: bool = False,
         outfit: tuple[int, int, int, int] | None = None) -> np.ndarray:
    """A smaller copy of the frame with the faces (and a held-up phone) boxed. The biggest face is orange.

    outfit: (left, top, right, bottom), the area the vision model would see for a compliment or rating (amber).
    """
    import cv2

    scale = STREAM_W / frame.shape[1]
    out = cv2.resize(frame, (STREAM_W, round(frame.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    mean = float(out.mean())
    if mean < DIM_BELOW:  # a dark room: brighten the operator's copy only (detection uses the real frame)
        out = cv2.convertScaleAbs(out, alpha=min(MAX_GAIN, TARGET_MEAN / max(mean, 1.0)), beta=0)
    target = max(seen.faces, key=lambda b: b[2] * b[3]) if seen.faces else None
    state = looking(seen)
    for box in seen.faces:
        x, y, w, h = (int(round(v * scale)) for v in box)
        main = box is target
        cv2.rectangle(out, (x, y), (x + w, y + h), ORANGE if main else GREY, 3 if main else 2)
        if main:
            _label(out, "looking at you" if state == "at_someone" else "turning to you", x, y, ORANGE)
    if outfit is not None:
        left, top, right, bottom = (int(round(v * scale)) for v in outfit)
        cv2.rectangle(out, (left, top), (right - 1, bottom - 1), AMBER, 2)
        _label(out, "what he compliments & rates", left, top + 28, AMBER)
    if phone is not None:
        x, y, w, h = (int(round(v * scale)) for v in (phone.x, phone.y, phone.w, phone.h))
        cv2.rectangle(out, (x, y), (x + w, y + h), GREEN, 3)
        _label(out, "phone: hold still" if phone_locked else "phone", x, y, GREEN)
    cx, cy = out.shape[1] // 2, out.shape[0] // 2  # small crosshair: the middle of his view
    cv2.line(out, (cx - 10, cy), (cx + 10, cy), WHITE, 1)
    cv2.line(out, (cx, cy - 10), (cx, cy + 10), WHITE, 1)
    return out


def _label(img: np.ndarray, text: str, x: int, y: int, colour: tuple[int, int, int]) -> None:
    import cv2

    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
    top = max(0, y - th - 10)
    cv2.rectangle(img, (x, top), (x + tw + 10, top + th + 10), colour, -1)
    cv2.putText(img, text, (x + 5, top + th + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, WHITE, 2, cv2.LINE_AA)


class LiveView:
    def __init__(
        self,
        mode: str,
        get_frame: Callable[[], np.ndarray | None],
        detect_faces: Callable[[np.ndarray], Sequence[Any]],
        phone_lock: Any = None,
        note: Callable[[], str | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        outfit: Callable[[tuple, list], tuple[int, int, int, int] | None] | None = None,
        extra: Callable[[], dict] = dict,
        actions: dict[str, Callable[[dict], tuple[bool, str]]] | None = None,
    ) -> None:
        self.mode = mode
        self._get_frame, self._detect = get_frame, detect_faces
        self._phone_lock, self._note, self._clock = phone_lock, note, clock
        self._outfit, self._extra = outfit, extra  # outfit: clothing_box(shape, faces), compliment mode only
        self.actions = actions or {}
        self.outfit_box: tuple[int, int, int, int] | None = None
        self.seen: Seen | None = None
        self.camera = False
        self.jpeg: bytes | None = None
        self._frame_no = 0
        self._new_frame = asyncio.Event()
        self._wanted_at = -1e9
        self._viewers = 0
        self._last_scan: tuple[str, float] | None = None

    def note_scan(self, kind: str) -> None:
        self._last_scan = (kind, self._clock())

    def want(self) -> None:
        self._wanted_at = self._clock()

    def watching(self) -> bool:
        return self._viewers > 0 or self._clock() - self._wanted_at < IDLE_AFTER_S

    def state(self) -> dict:
        phone_lock = self._phone_lock
        scan = None
        if self._last_scan:
            kind, at = self._last_scan
            scan = {"kind": kind, "text": SCAN_WORDS.get(kind, kind), "ago_s": round(self._clock() - at)}
        return {
            "mode": self.mode,
            "camera": self.camera,
            "faces": len(self.seen.faces) if self.seen else 0,
            "looking": looking(self.seen),
            "phone": bool(phone_lock is not None and phone_lock.locked),
            "phone_lock": phone_lock is not None,
            "last_scan": scan,
            "note": self._note(),
            "outfit": None if self._outfit is None else (self.outfit_box is not None),
            "actions": sorted(self.actions),
            **self._extra(),
        }

    async def step(self) -> None:
        import cv2

        frame = await asyncio.to_thread(self._get_frame)  # in memory only, never saved
        self.camera = frame is not None
        if frame is None:
            self.seen = None
            return
        faces = await asyncio.to_thread(self._detect, frame)
        self.seen = Seen([tuple(float(v) for v in f.bbox) for f in faces], frame.shape[1], frame.shape[0])
        self.outfit_box = self._outfit(frame.shape, list(faces)) if self._outfit is not None else None
        pl = self._phone_lock
        box = getattr(pl, "box", None) if pl is not None else None
        img = await asyncio.to_thread(draw, frame, self.seen, box, bool(pl is not None and pl.locked), self.outfit_box)
        ok, jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            self.jpeg = jpeg.tobytes()
            self._frame_no += 1
            self._new_frame.set()
            self._new_frame = asyncio.Event()

    async def run(self) -> None:
        while True:
            if self.watching():
                try:
                    await self.step()
                except Exception:
                    log.exception("live view step failed")
                await asyncio.sleep(1 / FPS)
            else:
                self.seen = self.outfit_box = None
                await asyncio.sleep(0.5)

    async def next_frame(self, after: int, timeout: float = 2.0) -> tuple[int, bytes | None]:
        if self._frame_no == after:
            try:
                await asyncio.wait_for(self._new_frame.wait(), timeout)
            except asyncio.TimeoutError:
                pass
        return self._frame_no, self.jpeg

    def stream_opened(self) -> None:
        self._viewers += 1

    def stream_closed(self) -> None:
        self._viewers -= 1


def make_view_app(view: LiveView) -> web.Application:
    @web.middleware
    async def cors(request: web.Request, handler):
        resp = await handler(request)
        origin = request.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:  # only the Field Desk on this Mac may read the status
            resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Cache-Control"] = "no-store"
        return resp

    async def vision(_: web.Request) -> web.Response:
        view.want()
        return web.json_response(view.state())

    async def camera(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame"})
        await resp.prepare(request)
        view.stream_opened()
        seen = -1
        try:
            while True:
                seen, jpeg = await view.next_frame(seen)
                if jpeg is None:
                    continue
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            view.stream_closed()
        return resp

    async def action(request: web.Request) -> web.Response:
        # JSON only and no CORS preflight answer, so only same-origin callers (the Field Desk server) can press it.
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "message": "json only"}, status=415)
        fn = view.actions.get(request.match_info["name"])
        if fn is None:
            return web.json_response({"ok": False, "message": "Not available in this mode."}, status=404)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        ok, message = fn(body if isinstance(body, dict) else {})
        return web.json_response({"ok": ok, "message": message}, status=200 if ok else 409)

    app = web.Application(middlewares=[cors])
    app.router.add_get("/vision", vision)
    app.router.add_post("/action/{name}", action)
    app.router.add_get("/camera.mjpg", camera)
    return app
