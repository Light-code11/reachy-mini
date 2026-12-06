"""The Field Desk with real controls: start/stop Reachy in any mode and see his startup checks.

Run with ./scripts/desk.sh, then open http://127.0.0.1:8790. The page (field-desk/) also shows his camera,
which his app serves at http://127.0.0.1:8781 while he's running.
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import signal
from pathlib import Path
from typing import Callable, Sequence

from aiohttp import ClientError, ClientSession, ClientTimeout, web

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
PAGE_DIR = ROOT / "field-desk"
MODES = ("greeter", "compliment", "roast", "mix", "operator", "translator")
TRANSCRIPT_URL = "http://127.0.0.1:8780"
VIEW_URL = "http://127.0.0.1:8781"
READY_LINE = "Press Ctrl+C here to stop Reachy"

# start.sh output -> one status per check: (check, text that means ok, texts that mean it failed)
CHECKS = (
    ("usb", "USB connected", ("USB isn't connected",)),
    ("mic", "Mic hears sound", ("mic is silent", "Couldn't find 'Reachy Mini Audio'")),
    ("motors", "Robot software running", ("Motors not responding", "Robot software crashed", "didn't start in 5 minutes")),
    ("camera", "Camera connected", ("didn't connect to the camera", "App isn't using the camera")),
    ("voice", "Voice connected", ("Voice not connected", "app crashed")),
)


def clean_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """This Python's environment minus the GStreamer/Python paths the venv adds at startup.

    The venv's gstreamer .pth files set GST_* and PYTHONPATH inside any Python that starts. If the robot
    software inherits them, its GStreamer python plugin segfaults (libgstpython.dylib). A terminal never
    has them, which is why ./scripts/start.sh worked there and crashed when launched from Python.
    """
    env = dict(os.environ if env is None else env)
    return {k: v for k, v in env.items() if not (k.startswith("GST_") or k in ("PYTHONPATH", "PYTHONHOME"))}


def parse_checks(output: str) -> dict[str, str]:
    """'ok', 'fail' or 'wait' for each startup check, from start.sh's output."""
    out = {}
    for name, good, bad in CHECKS:
        if any(b in output for b in bad):
            out[name] = "fail"
        elif good in output:
            out[name] = "ok"
        else:
            out[name] = "wait"
    return out


def usb_connected() -> bool:
    return bool(glob.glob("/dev/cu.usbmodem*"))


async def app_running() -> bool:
    proc = await asyncio.create_subprocess_exec("pgrep", "-f", "greeter.main", stdout=asyncio.subprocess.DEVNULL)
    return await proc.wait() == 0


class Launcher:
    """Runs scripts/start.sh and scripts/stop.sh, keeping the start script's output for the page."""

    def __init__(
        self,
        start_cmd: Callable[[str], Sequence[str]] = lambda mode: [str(ROOT / "scripts" / "start.sh"), mode],
        stop_cmd: Sequence[str] = (str(ROOT / "scripts" / "stop.sh"),),
        is_running: Callable[[], "asyncio.Future[bool] | object"] = app_running,
        usb: Callable[[], bool] = usb_connected,
    ) -> None:
        self._start_cmd, self._stop_cmd = start_cmd, list(stop_cmd)
        self._is_running, self._usb = is_running, usb
        self.proc: asyncio.subprocess.Process | None = None
        self.mode: str | None = None
        self.output: list[str] = []
        self.line_count = 0  # lines added this run, so the page prints each one once
        self.run_id = 0
        self.busy = False  # stopping

    async def status(self) -> dict:
        starting = self.proc is not None and self.proc.returncode is None
        out = "\n".join(self.output[-60:])
        ready = READY_LINE in out
        return {
            "running": bool(await self._is_running()),
            "starting": starting and not ready,
            "ready": starting and ready,
            "busy": self.busy,
            "mode": self.mode if starting else None,
            "usb": self._usb(),
            "checks": parse_checks(out) if self.output else None,
            "output": out,
            "lines": self.output[-60:],
            "line_count": self.line_count,
            "run": self.run_id,
            "view_url": VIEW_URL,
            "transcript_url": TRANSCRIPT_URL if (starting and self.mode == "translator") else None,
        }

    async def start(self, mode: str) -> tuple[bool, str]:
        if mode not in MODES:
            return False, "unknown mode"
        if self.busy:
            return False, "busy, try again in a moment"
        if (self.proc is not None and self.proc.returncode is None) or await self._is_running():
            return False, "Reachy is already running. Stop him first."
        self.mode, self.output, self.line_count = mode, [], 0
        self.run_id += 1
        self.proc = await asyncio.create_subprocess_exec(
            *self._start_cmd(mode), cwd=str(ROOT), env=clean_env(),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,  # its own process group, so stop can reach the whole tree
        )
        asyncio.get_running_loop().create_task(self._collect(self.proc))
        log.info("desk: started %s", mode)
        return True, "starting"

    async def stop(self) -> tuple[bool, str]:
        if self.busy:
            return False, "busy, try again in a moment"
        self.busy = True
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._stop_cmd, cwd=str(ROOT), env=clean_env(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            text = (await proc.communicate())[0].decode(errors="replace").strip()
            if self.proc is not None and self.proc.returncode is None:
                try:
                    os.killpg(self.proc.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
            self._add(text)
            log.info("desk: stopped (%s)", text)
            return proc.returncode == 0, text
        finally:
            self.busy = False

    async def _collect(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            line = line.replace("\x1b[32m✔\x1b[0m", "✔").replace("\x1b[31m✘\x1b[0m", "✘").replace("\x1b[33m!\x1b[0m", "!")
            self._add(line)
        await proc.wait()

    def _add(self, line: str) -> None:
        self.output = (self.output + [line])[-200:]
        self.line_count += 1


def make_desk_app(launcher: Launcher, page_dir: Path = PAGE_DIR) -> web.Application:
    def json_only(request: web.Request) -> web.Response | None:
        if request.content_type != "application/json":  # blocks cross-site form posts
            return web.json_response({"ok": False, "error": "json only"}, status=415)
        return None

    async def index(_: web.Request) -> web.FileResponse:
        return web.FileResponse(page_dir / "index.html")

    async def status(_: web.Request) -> web.Response:
        return web.json_response(await launcher.status(), dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def start(request: web.Request) -> web.Response:
        if (bad := json_only(request)) is not None:
            return bad
        try:
            mode = str((await request.json()).get("mode", ""))
        except (ValueError, AttributeError):
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        ok, msg = await launcher.start(mode)
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 409)

    async def stop(request: web.Request) -> web.Response:
        if (bad := json_only(request)) is not None:
            return bad
        ok, msg = await launcher.stop()
        return web.json_response({"ok": ok, "message": msg})

    async def action(request: web.Request) -> web.Response:
        """Operator buttons (e.g. Give a compliment): passed to Reachy's app, which only takes them from here."""
        if (bad := json_only(request)) is not None:
            return bad
        name = request.match_info["name"]
        if not name.isalpha():
            return web.json_response({"ok": False, "message": "bad action"}, status=400)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        try:
            async with ClientSession(timeout=ClientTimeout(total=5)) as s:
                async with s.post(f"{VIEW_URL}/action/{name}", json=body if isinstance(body, dict) else {}) as r:
                    return web.json_response(await r.json(), status=r.status)
        except (ClientError, asyncio.TimeoutError, ValueError):
            return web.json_response({"ok": False, "message": "Reachy's app isn't answering. Is he running?"}, status=503)

    app = web.Application()
    app.router.add_post("/action/{name}", action)
    app.router.add_get("/", index)
    app.router.add_get("/status", status)
    app.router.add_post("/start", start)
    app.router.add_post("/stop", stop)
    app.router.add_static("/", page_dir)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    port = int(os.environ.get("DESK_PORT", "8790"))
    print(f"Reachy Field Desk on http://127.0.0.1:{port}  (Ctrl+C closes the desk, not Reachy)", flush=True)
    web.run_app(make_desk_app(Launcher()), host="127.0.0.1", port=port, print=None)


if __name__ == "__main__":
    main()
