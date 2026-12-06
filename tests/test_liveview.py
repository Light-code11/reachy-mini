import asyncio
from dataclasses import dataclass

import numpy as np

from greeter.liveview import LiveView, Seen, draw, looking, make_view_app
from greeter.phone import Box


@dataclass
class Face:
    bbox: tuple


class Lock:
    locked = True
    box = Box(100, 100, 80, 160, 0.9)


def test_looking_at_a_centred_face_only():
    assert looking(None) == "nobody"
    assert looking(Seen([], 1920, 1080)) == "nobody"
    assert looking(Seen([(900, 480, 120, 120)], 1920, 1080)) == "at_someone"
    assert looking(Seen([(50, 480, 120, 120)], 1920, 1080)) == "sees_someone"
    # the biggest (closest) face decides
    assert looking(Seen([(50, 400, 300, 300), (900, 480, 60, 60)], 1920, 1080)) == "sees_someone"


def test_draw_shrinks_and_marks_the_frame():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    out = draw(frame, Seen([(900, 480, 120, 120)], 1920, 1080), Lock.box, True)
    assert out.shape == (540, 960, 3) and out.any()


async def test_streams_frames_and_status_only_while_watched(aiohttp_client):
    frames = []
    def get_frame():
        frames.append(1)
        return np.zeros((1080, 1920, 3), np.uint8)
    view = LiveView("greeter", get_frame, lambda f: [Face((900, 480, 120, 120))], Lock())
    task = asyncio.create_task(view.run())
    try:
        await asyncio.sleep(0.6)
        assert not frames  # nobody watching: the camera isn't touched
        client = await aiohttp_client(make_view_app(view))
        r = await client.get("/vision", headers={"Origin": "http://127.0.0.1:8790"})
        assert r.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:8790"
        r2 = await client.get("/vision", headers={"Origin": "https://evil.example"})
        assert "Access-Control-Allow-Origin" not in r2.headers
        for _ in range(40):
            s = await (await client.get("/vision")).json()
            if s["camera"]:
                break
            await asyncio.sleep(0.1)
        assert s["looking"] == "at_someone" and s["faces"] == 1 and s["phone"] and s["mode"] == "greeter"
        view.note_scan("success")
        assert (await (await client.get("/vision")).json())["last_scan"]["text"] == "checked in"
        resp = await client.get("/camera.mjpg")
        chunk = await asyncio.wait_for(resp.content.readuntil(b"\r\n\r\n"), 3)
        assert chunk.startswith(b"--frame") and b"image/jpeg" in chunk
        assert (await resp.content.readexactly(2)) == b"\xff\xd8"  # a JPEG
        resp.close()
    finally:
        task.cancel()


def test_outfit_box_is_drawn():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    plain = draw(frame, Seen([(900, 300, 120, 120)], 1920, 1080))
    boxed = draw(frame, Seen([(900, 300, 120, 120)], 1920, 1080), outfit=(780, 438, 1140, 1080))
    assert (boxed != plain).any()


async def test_compliment_button_and_outfit_status(aiohttp_client):
    from greeter.compliment import clothing_box
    pressed = []
    view = LiveView("compliment", lambda: np.zeros((1080, 1920, 3), np.uint8),
                    lambda f: [Face((900, 300, 120, 120))], outfit=clothing_box,
                    extra=lambda: {"last_compliment": None},
                    actions={"compliment": lambda body: (pressed.append(body) or True, "Complimenting now.")})
    await view.step()
    assert view.outfit_box == (780, 438, 1140, 1080)
    client = await aiohttp_client(make_view_app(view))
    s = await (await client.get("/vision")).json()
    assert s["outfit"] is True and s["actions"] == ["compliment"] and s["last_compliment"] is None
    assert (await client.post("/action/compliment", data="x")).status == 415  # no cross-site form posts
    r = await client.post("/action/compliment", json={})
    assert r.status == 200 and pressed == [{}]
    assert (await client.post("/action/dance", json={})).status == 404


def test_dark_frames_are_brightened_for_the_page_only():
    frame = np.full((1080, 1920, 3), 20, np.uint8)
    out = draw(frame, Seen([], 1920, 1080))
    assert out.mean() > 60 and frame.mean() == 20  # the real frame is untouched
