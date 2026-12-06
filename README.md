# Reachy Mini event robot

Apps for a [Reachy Mini Lite](https://huggingface.co/blog/reachy-mini) desktop robot (Pollen Robotics / Hugging Face) at live events. It runs on a Mac with Reachy plugged in by USB. Voice runs on OpenAI's realtime model, and outfit compliments use an OpenAI vision model.

There are six modes:

| Mode | Start with | What Reachy does |
|---|---|---|
| **Greeter** | `./scripts/start.sh` | Checks guests in from their Luma ticket QR code, welcomes them by first name, gives the odd outfit compliment and answers questions about the event. |
| **Compliment** | `./scripts/start.sh compliment` | Compliments everyone who walks up, with a specific detail ("Love that black jacket!"). |
| **Roast** | `./scripts/start.sh roast` | A friendly roast of each guest's outfit ("Bold choice wearing the lanyard as your main accessory"). Three levels: Playful, Spicy, Savage (default). Set `ROAST_LEVEL` in `.env` or switch live on the Field Desk. Clothes and style only, never the person. |
| **Mix** | `./scripts/start.sh mix` | For each person he picks at random: a compliment or a roast (at the roast level). |
| **Operator** | `./scripts/start.sh operator` | He waits for you: press **Give a compliment** or **Roast them** on the Field Desk. The **Auto / Manual** switch flips between this and Mix while he runs. |
| **Translator** | `./scripts/start.sh translator` | Relays a conversation between two people on his left and right, each in their own language. A live transcript, always with English, is at http://127.0.0.1:8780. |

Stop any mode with **Ctrl+C** in the start window, or `./scripts/stop.sh` from any terminal. Always stop him before you power Reachy off or unplug him.

**Field Desk (buttons instead of commands).** Run `./scripts/desk.sh` and leave the window open. It opens http://127.0.0.1:8790, where you can:
- start Reachy in any mode, and stop him
- watch each startup check (USB, motors, camera, mic, voice)
- see what his camera sees while he runs, with a box on the face he's looking at and on any phone held up for a QR scan, plus the last check-in result.
- in compliment and roast modes, see the amber box he compliments (or roasts) and rates (only that part goes to the vision model), read his last compliment, and press **Give a compliment** (**Roast them** in roast mode) to make him do it now.

It notices on its own when you plug Reachy in. Closing the desk doesn't stop Reachy.

## Try the Field Desk without a robot

Download or clone the repository, then open `field-desk/index.html` in your browser. Opened as a file, it's an offline demo: no robot, Python or API key needed. To control a real Reachy, use `./scripts/desk.sh` instead (above).

Choose up to two modes and click **Start preview**. For example, **Greeter** and **Translator** welcome a guest in English and Spanish. Type `sample` in the operator console for another scripted exchange, or `help` to see the commands.

If the Reachy Mini daemon is running on the same computer on port 8000, click **Mirror local Reachy** to follow the robot’s movements on screen. The mirror only reads its pose. To run live voice or move the physical robot, use the event app described below.

## Setup (once)

You need macOS, Python 3.12, `ffmpeg` (`brew install ffmpeg`), a Reachy Mini Lite and an OpenAI API key.

```bash
git clone https://github.com/Light-code11/reachy-mini.git && cd reachy-mini
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # then put your OPENAI_API_KEY in .env
./scripts/get_phone_model.sh   # optional: YOLO11n (~11 MB) so Reachy keeps a held-up phone centred at check-in
```

`.env` is git-ignored. Never commit it.

## Run

1. Plug in Reachy's power adapter, switch him on and connect his USB cable to the Mac.
2. Run `./scripts/start.sh [compliment | translator]`.

   The script checks each part in turn and stops with a plain-English fix if something's wrong:
   - USB
   - microphone (if it's silent, unplug the USB for 5 seconds and run the script again)
   - motors
   - camera
   - speaker volume (`REACHY_VOLUME` in `.env`)
   - voice connection

   The first start after a reboot can take a few minutes.
3. Run `./scripts/stop.sh` (or press Ctrl+C) when you're done.

Logs go to `logs/greeter.log` (the app) and `daemon.log` (the robot software).

## Voice commands

| Say | Mode | Effect |
|---|---|---|
| "Reachy, be quiet" / "shut up" / "stop talking" | compliment, roast, mix, operator | He stops talking at once and stays silent until woken. |
| "Reachy, wake up" | compliment, roast, mix, operator | He talks and compliments again. |
| "Reachy, do a dance" / "dance for us" | compliment, roast, mix, operator | He does a random dance from Pollen's [dances library](https://github.com/pollen-robotics/reachy_mini_dances_library) for about 6 seconds. |
| "Rate my fit" | greeter, compliment, roast, mix, operator | He scores the outfit out of 10 (a cheekier score in roast mode). |
| "Reachy, new conversation" | translator | He forgets both languages and asks again. |

## Greeter mode: Luma check-in

Greeter mode reads check-ins from Luma's own scanner page through a small Chrome extension, **Reachy Greeter Bridge**. It doesn't use the Luma API, and it never sees your Luma login.

**Full setup and troubleshooting: [docs/chrome-extension.md](docs/chrome-extension.md).** In short:

1. In `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and pick the repo's `extension/` folder.
2. Run `./scripts/start.sh`, then open `https://luma.com/check-in/<your-event-id>/scan` in Chrome.
3. Choose the **Reachy Mini Camera** and check the header says **"Express Mode On"**.
4. After pulling new code, click the reload arrow on the extension in `chrome://extensions`, then reload the scanner tab.

Set `EVENT_URL` (the public Luma event page) and `EVENT_NAME` in `.env`. Reachy reads the event page so he can answer questions about it. Put extra facts, such as Wi-Fi or where the toilets are, in `data/event_extra.md`.

## Privacy

- Camera frames stay in memory and are never saved.
- The Field Desk's camera view streams only to this Mac (127.0.0.1:8781), and only while the page is open.
- Only a crop from the shoulders down goes to the vision model. Other people's faces are blacked out first.
- Voice audio streams to OpenAI's realtime API.
- `logs/` (which holds transcripts and guest names) is git-ignored.

## Development

```bash
.venv/bin/python -m pytest -q          # Python tests
node --test extension/parse.test.mjs    # extension tests
```

| Path | What's there |
|---|---|
| `greeter/main.py` | Entry point and the modes |
| `greeter/robot.py` | Moves, searching for people, turning, dancing |
| `greeter/voice.py` | OpenAI realtime session |
| `greeter/complimenter.py` | Compliment mode and the quiet/wake/dance commands |
| `greeter/translator.py` | Translator mode |
| `docs/runbook.md` | Event-day checklist and troubleshooting |
| `docs/chrome-extension.md` | Installing and checking the Luma scanner extension |
| `extension/` | The Chrome extension (Reachy Greeter Bridge) |
