import asyncio
import sys

from greeter.desk import Launcher, clean_env, make_desk_app, parse_checks


def launcher(running=False, usb=True):
    async def is_running(): return running
    script = ("import time; print('  ✔ USB connected (/dev/x)'); print('  ✔ Robot software running, motors on'); "
              "print('Press Ctrl+C here to stop Reachy'); time.sleep(5)")
    return Launcher(start_cmd=lambda mode: [sys.executable, "-u", "-c", script],
                    stop_cmd=[sys.executable, "-c", "print('Reachy is stopped.')"],
                    is_running=is_running, usb=lambda: usb)


async def test_start_reports_checks_and_lines_then_stop(aiohttp_client):
    l = launcher()
    client = await aiohttp_client(make_desk_app(l))
    assert (await client.post("/start", json={"mode": "translator"})).status == 200
    for _ in range(50):
        s = await (await client.get("/status")).json()
        if s["ready"]:
            break
        await asyncio.sleep(0.05)
    assert s["ready"] and s["mode"] == "translator" and s["transcript_url"].endswith(":8780")
    assert s["checks"] == {"usb": "ok", "mic": "wait", "motors": "ok", "camera": "wait", "voice": "wait"}
    assert s["line_count"] == 3 and s["lines"][-1].startswith("Press Ctrl+C") and s["view_url"].endswith(":8781")
    assert (await client.post("/start", json={"mode": "greeter"})).status == 409  # already running
    r = await (await client.post("/stop", json={})).json()
    assert r["ok"] and "stopped" in r["message"]
    await asyncio.wait_for(l.proc.wait(), 5)  # stop also ends the start script


async def test_refuses_bad_mode_form_posts_and_double_start(aiohttp_client):
    client = await aiohttp_client(make_desk_app(launcher(running=True)))
    assert (await client.post("/start", json={"mode": "party"})).status == 409
    assert (await client.post("/start", data="mode=greeter")).status == 415
    assert (await client.post("/start", json={"mode": "greeter"})).status == 409  # app already running


async def test_serves_the_field_desk(aiohttp_client):
    client = await aiohttp_client(make_desk_app(launcher()))
    assert "Field Desk" in await (await client.get("/")).text()
    assert (await client.get("/portrait-motion.js")).status == 200


def test_child_env_drops_the_venv_gstreamer_paths():
    env = clean_env({"PATH": "/bin", "GST_PLUGIN_PATH_1_0": "x", "PYTHONPATH": "y", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h"}


def test_failed_checks():
    out = "  ✔ USB connected\n  ✘ Reachy's mic is silent (-91 dB)."
    assert parse_checks(out)["mic"] == "fail" and parse_checks(out)["usb"] == "ok"


async def test_action_without_reachy_running_says_so(aiohttp_client, monkeypatch):
    import greeter.desk as desk
    monkeypatch.setattr(desk, "VIEW_URL", "http://127.0.0.1:9")  # nothing listens here
    client = await aiohttp_client(make_desk_app(launcher()))
    r = await client.post("/action/compliment", json={})
    assert r.status == 503 and "isn't answering" in (await r.json())["message"]
    assert (await client.post("/action/compliment", data="x")).status == 415
