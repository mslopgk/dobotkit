"""Tests for motion command RPC wrappers (PTP, CP, ARC, jog, ...)."""
from tests.conftest import FakeClient
from dobotkit.arm.commands.motion import MotionMixin


class _Cmds(MotionMixin):
    """Compose MotionMixin for testing (avoids importing concurrent sibling edits)."""
    pass


def test_set_ptp_cmd_maps_params_and_returns_index():
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 12}})
    idx = _Cmds(c, "COM8").set_ptp_cmd(2, 220.0, 0.0, 40.0, 0.0, queued=True)
    assert idx == 12
    m, p = c.find_call("Magician.SetPTPCmd")
    assert p == {"portName": "COM8", "ptpMode": 2, "x": 220.0, "y": 0.0,
                 "z": 40.0, "r": 0.0, "isQueued": True, "isWaitForFinish": False}


def test_set_ptp_cmd_wait_finish_sends_is_wait_for_finish():
    """``wait_finish=True`` sends ``isWaitForFinish=True`` so DobotLink blocks
    until the move physically completes (matching DobotLab's behaviour)."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 7}})
    idx = _Cmds(c, "COM8").set_ptp_cmd(2, 220.0, 0.0, 40.0, 0.0, queued=True, wait_finish=True)
    assert idx == 7
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["isWaitForFinish"] is True


def test_get_pose_passthrough():
    pose = {"x": 214.0, "y": 0.0, "z": 0.0, "r": 0.0, "jointAngle": [0, 25, 67, 0]}
    c = FakeClient(results={"Magician.GetPose": pose})
    assert _Cmds(c, "COM8").get_pose() == pose


def test_set_wait_cmd_maps_timeout():
    c = FakeClient(results={"Magician.SetWAITCmd": {"queuedCmdIndex": 3}})
    assert _Cmds(c, "COM8").set_wait_cmd(200, queued=True) == 3
    _, p = c.find_call("Magician.SetWAITCmd")
    assert p == {"portName": "COM8", "timeout": 200, "isQueued": True}


def test_wait_finish_sends_dobotlink_action_timeout():
    """★ 2026-11-24 실측: isWaitForFinish 에 `timeout`(ms) 을 안 주면 DobotLink 가 약 5초 뒤
    'action timeout'(code 160) 을 내고 **팔을 그 자리에 멈춘다**. 느린 속도·긴 이동에서
    팔이 중간에 서던 원인. DobotLab 도 SetPTPCmd/SetHOMECmd 에 timeout 을 붙여 보낸다."""
    from tests.conftest import FakeClient
    from dobotkit.arm.commands import ArmCommands
    c = FakeClient(result={"queuedCmdIndex": 1})
    cmds = ArmCommands(c, "COM8")
    cmds.set_ptp_cmd(2, 1, 2, 3, 0, wait_finish=True)
    cmds.set_home_cmd(wait_finish=True)
    for m in ("Magician.SetPTPCmd", "Magician.SetHOMECmd"):
        p = c.find_call(m)[1]
        assert p["timeout"] >= 60000, m


def test_no_wait_does_not_send_timeout():
    from tests.conftest import FakeClient
    from dobotkit.arm.commands import ArmCommands
    c = FakeClient(result={"queuedCmdIndex": 1})
    ArmCommands(c, "COM8").set_ptp_cmd(2, 1, 2, 3, 0, wait_finish=False)
    assert "timeout" not in c.find_call("Magician.SetPTPCmd")[1]
