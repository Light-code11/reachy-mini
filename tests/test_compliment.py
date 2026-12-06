import asyncio
from types import SimpleNamespace

import numpy as np
from reachy_mini.vision.face_detector import Face

from greeter.compliment import crop_below_face, rate_outfit, suggest_compliment

FRAME = np.zeros((720, 1280, 3), np.uint8)


def face(x, y, w, h):
    return Face(bbox=(x, y, w, h), right_eye=(0, 0), left_eye=(0, 0), nose=(0, 0))


def test_crop_returns_none_without_face():
    assert crop_below_face(FRAME, []) is None


def test_crop_starts_below_chin():
    crop = crop_below_face(FRAME, [face(600, 100, 100, 120)])
    assert crop is not None and crop.shape[0] == 720 - int(100 + 120 + 0.15 * 120)


def test_crop_width_is_three_face_widths_clamped():
    crop = crop_below_face(FRAME, [face(600, 100, 100, 120)])
    assert crop.shape[1] == 300  # centre 650 ± 150
    edge = crop_below_face(FRAME, [face(0, 100, 100, 120)])
    assert edge.shape[1] == 200  # clamped at the left edge: 0..200


def test_crop_uses_largest_face():
    crop = crop_below_face(FRAME, [face(100, 50, 40, 40), face(600, 100, 100, 120)])
    assert crop.shape[0] == 720 - int(100 + 120 + 0.15 * 120)


def test_crop_too_short_returns_none():
    assert crop_below_face(FRAME, [face(600, 500, 100, 150)]) is None  # chin near the bottom


class FakeClient:
    def __init__(self, text=None, delay=0.0, error=None):
        async def create(**kwargs):
            self.kwargs = kwargs
            await asyncio.sleep(delay)
            if error:
                raise error
            return SimpleNamespace(output_text=text)
        self.responses = SimpleNamespace(create=create)


async def test_suggest_returns_compliment():
    c = FakeClient("Love the Japanese design on your shirt!")
    assert await suggest_compliment(c, "m", b"jpg") == "Love the Japanese design on your shirt!"
    content = c.kwargs["input"][0]["content"]
    assert content[1]["image_url"].startswith("data:image/jpeg;base64,")


async def test_suggest_returns_none_for_NONE():
    assert await suggest_compliment(FakeClient(" NONE. "), "m", b"jpg") is None


async def test_suggest_returns_none_for_empty():
    assert await suggest_compliment(FakeClient(""), "m", b"jpg") is None


async def test_suggest_returns_none_on_timeout():
    assert await suggest_compliment(FakeClient("Nice!", delay=10), "m", b"jpg", timeout_s=0.1) is None


async def test_suggest_returns_none_on_error():
    assert await suggest_compliment(FakeClient(error=RuntimeError("api down")), "m", b"jpg") is None


def test_crop_rejected_when_another_face_is_inside_it():
    tall = face(600, 100, 100, 120)        # crop: y 238..720, x 500..800
    companion = face(620, 400, 80, 90)     # shorter person behind, face inside that region
    assert crop_below_face(FRAME, [tall, companion]) is None


def test_crop_kept_when_other_face_is_outside_it():
    tall = face(600, 100, 100, 120)
    far_left = face(50, 300, 80, 90)       # beside, outside the crop's x-range
    assert crop_below_face(FRAME, [tall, far_left]) is not None


async def test_rate_outfit_returns_rating():
    from greeter.compliment import rate_outfit
    c = FakeClient("Solid 9 out of 10! That print is doing a lot of work.")
    assert await rate_outfit(c, "m", b"jpg") == "Solid 9 out of 10! That print is doing a lot of work."
    assert "out of 10" in c.kwargs["input"][0]["content"][0]["text"]


async def test_rate_outfit_none_and_errors():
    from greeter.compliment import rate_outfit
    assert await rate_outfit(FakeClient("NONE"), "m", b"jpg") is None
    assert await rate_outfit(FakeClient(error=RuntimeError("x")), "m", b"jpg") is None


def test_compliment_prompt_always_finds_something():
    from greeter.compliment import PROMPT
    assert "always" in PROMPT.lower() and "colour" in PROMPT


async def test_roast_mode_uses_the_roast_prompts_with_the_same_limits():
    c = FakeClient("That lanyard is doing a lot of heavy lifting for this outfit.")
    for level in (1, 2, 3):
        assert await suggest_compliment(c, "m", b"jpg", avoid=["old line"], roast=level)
        prompt = c.kwargs["input"][0]["content"][0]["text"]
        assert "roast" in prompt and "Never mention their body, face" in prompt and "old line" in prompt
        assert c.kwargs["temperature"] == 1.1
    c2 = FakeClient("3/10")
    await rate_outfit(c2, "m", b"jpg", roast=3)
    assert "roast-style rating" in c2.kwargs["input"][0]["content"][0]["text"] and "between 1 and 6" in c2.kwargs["input"][0]["content"][0]["text"]
    c3 = FakeClient("Nice!")
    await suggest_compliment(c3, "m", b"jpg")
    assert "roast" not in c3.kwargs["input"][0]["content"][0]["text"] and "temperature" not in c3.kwargs  # unchanged


def test_roast_levels_get_harsher_but_keep_the_rules():
    from greeter.compliment import roast_prompt
    from greeter.complimenter import roast_instructions
    assert "Gentle" in roast_prompt(1) and "brutal" in roast_prompt(2) and "ruthless" in roast_prompt(3)
    assert roast_prompt(9) == roast_prompt(3)  # unknown level: the default
    for level in (1, 2, 3):
        assert "Never mention their body, face, skin, hair" in roast_prompt(level)
        assert "Never comment on body, face, skin, hair" in roast_instructions(level)


def test_dark_crops_are_brightened_before_the_vision_model():
    frame = np.full((1080, 1920, 3), 20, np.uint8)
    crop = crop_below_face(frame, [Face(bbox=(900, 200, 120, 120), right_eye=(0, 0), left_eye=(0, 0), nose=(0, 0))])
    assert crop is not None and crop.mean() > 60 and frame.mean() == 20
    bright = np.full((200, 200, 3), 150, np.uint8)
    from greeter.compliment import brighten_if_dark
    assert brighten_if_dark(bright) is bright
