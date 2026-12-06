"""Face-free clothing crop and an optional one-line compliment from a vision model."""
from __future__ import annotations

import asyncio
import base64
import logging

import numpy as np

log = logging.getLogger(__name__)

PROMPT = (
    "This photo shows a person's outfit from the shoulders down. You must always give them a compliment. "
    "Best: something unique and specific, like a design or print, a logo or slogan, a jacket, a bag, "
    "jewellery, a lanyard, or a fun detail. If nothing stands out, compliment the colour or style of "
    "what they're wearing, e.g. 'That black shirt looks great on you!'. Reply with ONE short, warm "
    "compliment of at most 12 words, addressed to them as 'you'. Never mention body, face, age, weight, "
    "or anything personal. Only if the image shows no clothing at all (blank, too dark, or no person), "
    "reply exactly NONE."
)

MIN_CROP_HEIGHT = 80


def clothing_box(shape: tuple, faces: list) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the region below the largest face's chin, or None if there isn't a safe one.

    This is exactly what goes to the vision model for compliments and outfit ratings (the Field Desk draws it).
    """
    if not faces:
        return None
    guest = max(faces, key=lambda f: f.bbox[2] * f.bbox[3])
    x, y, w, h = guest.bbox
    height, width = shape[:2]
    top = int(y + h + 0.15 * h)
    cx = x + w / 2
    left, right = max(0, int(cx - 1.5 * w)), min(width, int(cx + 1.5 * w))
    if height - top < MIN_CROP_HEIGHT or right <= left:
        return None
    for f in faces:  # e.g. a shorter companion standing behind the guest
        if f is guest:
            continue  # the crop already starts below the guest's own chin
        fx, fy, fw, fh = f.bbox
        mx, my = 0.2 * fw, 0.2 * fh
        if fx - mx < right and fx + fw + mx > left and fy - my < height and fy + fh + my > top:
            return None
    return left, top, right, height


def crop_below_face(frame: np.ndarray, faces: list) -> np.ndarray | None:
    """Return the region below the largest face's chin, or None (never a crop that could include a face)."""
    box = clothing_box(frame.shape, faces)
    if box is None:
        return None
    left, top, right, bottom = box
    return frame[top:bottom, left:right]


RATE_PROMPT = (
    "A guest asked a friendly robot to rate their outfit. This photo shows it from the shoulders down. "
    "Reply with ONE short, playful rating sentence of at most 20 words that gives a score out of 10 "
    "(always between 7 and 10) and names one specific thing you like: a colour, print, logo, layer, "
    "or accessory. Address them as 'you'. Only rate the clothes; never mention body, face, age, or weight. "
    "Only if the image shows no clothing at all (blank, too dark, or no person), reply exactly NONE."
)


VARY_PROMPT = (
    " Pick the most distinctive thing you can see and name it precisely (colour plus item, print, logo, texture, "
    "accessory). Even a plain item counts: 'Love that navy t-shirt!' is great. Vary your wording. You still must "
    "give a compliment; just phrase it differently from these lines you said to other people earlier: "
)


# Roast mode: a friendly comedy roast of the outfit only. Same privacy rules: the crop is from below the chin.
_ROAST_RULES = (
    "Only roast the clothes and accessories they chose: colours, prints, logos, fit of the garment, how it's put "
    "together. Never mention their body, face, skin, hair, height, weight, age, gender, race, disability, or "
    "anything religious or cultural (if you see a religious or cultural item, roast something else). No swearing, "
    "nothing sexual, nothing cruel. Be savage about the outfit, but it must still be a joke the person laughs at too."
)
ROAST_PROMPT = (
    "You are a savage robot comedian at a roast battle, and the crowd wants blood (about outfits only). This photo "
    "shows a guest's outfit from the shoulders down. Reply with ONE brutal, punchy roast of at most 18 words, "
    "addressed to them as 'you'. Go for a real burn, not a compliment: no praise, no 'rocking it', no 'love the', "
    "no softening question at the end. Name something specific you can see, then hit it with a sharp comparison or "
    "punchline. The level we want: 'That jacket has three stripes and zero ideas.' / 'Those stripes are so loud my "
    "microphone filed a noise complaint.' / 'You dressed like a stock photo of a guy who says \"let's circle back\".' / "
    "'Black hoodie at a tech event. Bold of you to dress like every unpaid intern in history.' "
    + _ROAST_RULES + " Only if the image shows no clothing at all (blank, too dark, or no person), reply exactly NONE."
)
ROAST_VARY_PROMPT = (
    " Pick the most distinctive thing you can see and name it precisely (colour plus item, print, logo, accessory). "
    "Vary your jokes. You still must roast them; just make it different from these lines you said to other people "
    "earlier: "
)
ROAST_RATE_PROMPT = (
    "A guest asked a cheeky robot comedian to rate their outfit. This photo shows it from the shoulders down. Reply "
    "with ONE savage, punchy roast-style rating of at most 22 words that gives a score out of 10 (always between 3 "
    "and 8) and tears into one specific thing you can see. No praise. " + _ROAST_RULES + " Address them as 'you'. Only if the image "
    "shows no clothing at all (blank, too dark, or no person), reply exactly NONE."
)


async def suggest_compliment(client, model: str, crop_jpeg: bytes, timeout_s: float = 4.0,
                             avoid: list[str] | None = None, roast: bool = False) -> str | None:
    base, vary = (ROAST_PROMPT, ROAST_VARY_PROMPT) if roast else (PROMPT, VARY_PROMPT)
    prompt = base + (vary + " | ".join(avoid) if avoid else "")
    return await _ask_about_outfit(client, model, crop_jpeg, prompt, timeout_s, max_tokens=70,
                                   label="roast" if roast else "compliment", temperature=1.1 if roast else None)


async def rate_outfit(client, model: str, crop_jpeg: bytes, timeout_s: float = 6.0, roast: bool = False) -> str | None:
    return await _ask_about_outfit(client, model, crop_jpeg, ROAST_RATE_PROMPT if roast else RATE_PROMPT,
                                   timeout_s, max_tokens=80, label="fit roast" if roast else "fit rating",
                                   temperature=1.1 if roast else None)


async def _ask_about_outfit(client, model, crop_jpeg, prompt, timeout_s, max_tokens, label,
                            temperature: float | None = None) -> str | None:
    data_url = "data:image/jpeg;base64," + base64.b64encode(crop_jpeg).decode("ascii")
    try:
        response = await asyncio.wait_for(
            client.responses.create(
                model=model,
                input=[{
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": prompt},
                        {"type": "input_image", "image_url": data_url},
                    ],
                }],
                max_output_tokens=max_tokens,
                **({"temperature": temperature} if temperature is not None else {}),
            ),
            timeout=timeout_s,
        )
    except Exception as e:  # timeout, network, API errors: no compliment is fine
        log.info("%s skipped: %s", label, e)
        return None
    text = (getattr(response, "output_text", None) or "").strip()
    if not text or text.strip(" .!").upper() == "NONE":
        log.info("%s: model found nothing to say", label)
        return None
    log.info("%s: %s", label, text)
    return text
