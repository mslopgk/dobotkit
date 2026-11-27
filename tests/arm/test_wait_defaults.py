"""기본으로 기다린다 (0.2.3, 2026-11-24 사용자 결정).

블록이 만드는 코드는 wait 인자를 못 넣는다(robotSpecs.json 에 wait 파라미터 없음). 그래서
`팔.move_to(…)`, `팔.grip(True)` 가 **그 줄에서 끝나야** 블록 순서대로 움직인다. 예전에는 전부
큐에만 넣고 바로 넘어가서, 잡기 전에 들어 올리거나(덜 잡힘) 카메라가 팔 도착 전에 찍거나,
프로그램이 끝나며 남은 동작이 잘렸다.
"""
import pytest

from tests.conftest import FakeClient
from dobotkit.arm.magicianlite import MagicianLite


def _arm(**results):
    base = {
        "Magician.SetPTPCmd": {"queuedCmdIndex": 2},
        "Magician.SetEndEffectorGripper": {"queuedCmdIndex": 3},
        "Magician.SetEndEffectorSuctionCup": {"queuedCmdIndex": 3},
        "Magician.SetServoAngle": {"queuedCmdIndex": 3},
        "Magician.SetWAITCmd": {"queuedCmdIndex": 4},
        "Magician.GetQueuedCmdCurrentIndex": {"queuedCmdIndex": 4},
    }
    base.update(results)
    c = FakeClient(results=base)
    return MagicianLite(port="COM8", auto_connect=False, _client=c), c


def test_move_to_waits_by_default():
    arm, c = _arm()
    arm.move_to(200, 0, 40)
    assert c.find_call("Magician.SetPTPCmd")[1]["isWaitForFinish"] is True


def test_move_relative_waits_by_default():
    arm, c = _arm()
    arm.move_relative(dz=10)
    assert c.find_call("Magician.SetPTPCmd")[1]["isWaitForFinish"] is True


def test_move_wait_false_still_queues_only():
    arm, c = _arm()
    arm.move_to(200, 0, 40, wait=False)
    assert c.find_call("Magician.SetPTPCmd")[1]["isWaitForFinish"] is False


@pytest.fixture
def sleeps(monkeypatch):
    """time.sleep 을 기록만 하게 바꾼다(테스트가 실제로 쉬지 않게)."""
    import dobotkit.arm.magicianlite as ml
    rec = []
    monkeypatch.setattr(ml.time, "sleep", lambda s: rec.append(s))
    return rec


def test_grip_waits_then_settles_by_default(sleeps):
    """잡은 동작이 **실행된 뒤**(큐 확인 후) 공기 압력이 찰 시간만큼 머문다.
    큐 안 SetWAITCmd 는 쓰지 않는다 — 인덱스가 명령 시작 시점에 올라 기다림이 일찍 풀린다(실측)."""
    arm, c = _arm()
    arm.grip(True)
    m = c.methods_called()
    i = m.index("Magician.SetEndEffectorGripper")
    assert "Magician.GetQueuedCmdCurrentIndex" in m[i:]
    assert "Magician.SetWAITCmd" not in m
    assert sleeps and sleeps[-1] >= 0.3


def test_suck_waits_then_settles_by_default(sleeps):
    arm, c = _arm()
    arm.suck(True)
    m = c.methods_called()
    assert "Magician.GetQueuedCmdCurrentIndex" in m[m.index("Magician.SetEndEffectorSuctionCup"):]
    assert sleeps and sleeps[-1] >= 0.3


def test_effector_settle_zero_does_not_sleep(sleeps):
    arm, c = _arm()
    arm.grip(True, settle=0)
    assert sleeps == []


def test_effector_wait_false_queues_only(sleeps):
    arm, c = _arm()
    arm.grip(True, wait=False)
    m = c.methods_called()
    assert "Magician.GetQueuedCmdCurrentIndex" not in m
    assert sleeps == []


def test_servo_waits_by_default():
    arm, c = _arm()
    arm.servo(1, 90)
    assert "Magician.GetQueuedCmdCurrentIndex" in c.methods_called()


def test_set_speed_and_disconnect_stay_immediate():
    """정지 버튼·속도 변경은 기다리지 않는다(정지 버튼이 바로 먹어야 안전)."""
    arm, c = _arm()
    arm.set_speed(30)
    arm.disconnect()
    assert "Magician.GetQueuedCmdCurrentIndex" not in c.methods_called()
