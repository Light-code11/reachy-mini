import asyncio

from greeter.drive import DRIVE_IDLE_S, MAX_BODY_DEG, MAX_HEAD_DEG, MAX_PITCH_DEG, Drive, plan


def test_plan_steps_and_limits():
    yaw, pitch, body = plan("left", 0, 0, 0)
    assert yaw > 0 and pitch == 0 and body == 0  # his left is positive yaw
    assert plan("right", 0, 0, 0)[0] < 0
    assert plan("down", 0, 0, 0)[1] > 0 and plan("up", 0, 0, 0)[1] < 0
    assert plan("left", MAX_HEAD_DEG, 0, 0)[0] == MAX_HEAD_DEG  # head can't twist past its limit
    assert plan("down", 0, MAX_PITCH_DEG, 0)[1] == MAX_PITCH_DEG
    yaw, pitch, body = plan("body_left", 10, 5, 0)
    assert body == 30 and yaw == 40 and pitch == 5  # the head turns with the body
    assert plan("body_left", MAX_BODY_DEG, 0, MAX_BODY_DEG)[2] == MAX_BODY_DEG
    assert plan("center", 50, 12, 30) == (30, 0.0, 30)  # straight ahead from where his body points


class Rig:
    def __init__(self, busy=False):
        self.t = 0.0; self.gotos = []; self.tracking = []; self.busy = busy
        async def track(on): self.tracking.append(on)
        self.drive = Drive(lambda **kw: self.gotos.append(kw), track, lambda: (5.0, 0.0, 0.0),
                           busy=lambda: self.busy, clock=lambda: self.t)

    async def settle(self):
        while self.drive._tasks:
            await asyncio.gather(*list(self.drive._tasks))


async def test_first_press_takes_over_then_idle_hands_back():
    rig = Rig()
    assert rig.drive.state() == {"drive": None}
    ok, _ = rig.drive.press({"move": "left"})
    await rig.settle()
    assert ok and rig.drive.active and rig.tracking == [False] and len(rig.gotos) == 1
    assert rig.drive.state()["drive"]["head"] == 17  # started from his real head yaw (5) plus one step
    rig.t = DRIVE_IDLE_S + 1
    task = asyncio.ensure_future(rig.drive.run(every_s=0.01))
    await asyncio.sleep(0.05); task.cancel()
    assert not rig.drive.active and rig.tracking[-1] is True


async def test_gestures_return_to_pose_and_release_button():
    rig = Rig()
    for move in ("nod", "shake", "wiggle"):
        assert rig.drive.press({"move": move})[0]
    await rig.settle()
    assert len(rig.gotos) == 3 + 1 + 4 + 1 + 4 + 1
    assert rig.drive.press({"move": "release"})[0]
    await rig.settle()
    assert not rig.drive.active and rig.tracking[-1] is True


def test_refuses_while_busy_or_unknown():
    rig = Rig(busy=True)
    assert not rig.drive.press({"move": "left"})[0]
    assert not rig.drive.press({"move": "jump"})[0]
    assert not rig.drive._tasks
