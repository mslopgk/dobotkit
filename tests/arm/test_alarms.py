"""경보(알람) 읽기·해제 — dobotkit.arm.alarms + MagicianLite.alarms/clear_alarms/check_alarms.

코드표 근거: DobotLab(=Dobot 공식 블록코딩 앱) 내부 알람 표. 비트 n 이 켜지면 코드 n 경보.
DobotLab 은 각 코드를 0(자리 옮긴 뒤 해제)·1(그냥 해제)·2(재시작 권장)로 분류한다.
"""
import warnings

import pytest

from tests.conftest import FakeClient
from dobotkit.arm.alarms import Alarm, decode_alarms
from dobotkit.arm.magicianlite import MagicianLite
from dobotkit.exceptions import DobotAlarmError


def _state(*codes):
    """경보 코드들을 켠 GetAlarmsState 응답(state=바이트 배열)을 만든다."""
    b = [0] * 16
    for c in codes:
        b[c // 8] |= 1 << (c % 8)
    return {"state": b}


# -- decode -------------------------------------------------------------------

def test_decode_bit_index_is_code():
    # byte12 bit3 = 99 = 과열 (현장에서 "byte12=0x08" 로 보이던 그 경보)
    alarms = decode_alarms(_state(99))
    assert [a.code for a in alarms] == [99]
    assert alarms[0].action == "restart"
    assert "과열" in alarms[0].message


def test_decode_actions_follow_dobotlab_types():
    by = {a.code: a.action for a in decode_alarms(_state(16, 64, 80, 104))}
    assert by == {16: "clear", 64: "move", 80: "move", 104: "restart"}


def test_decode_ignores_power_on_reset_bit():
    """코드 0(전원 투입 후 리셋)은 모션을 막지 않으므로 '경보'로 치지 않는다."""
    assert decode_alarms(_state(0)) == []


def test_decode_unknown_code_is_kept_not_dropped():
    alarms = decode_alarms(_state(120))
    assert alarms[0].code == 120 and alarms[0].action == "unknown"


@pytest.mark.parametrize("resp", [None, {}, {"state": []}, {"alarms": []}, [0, 0, 0]])
def test_decode_empty_shapes(resp):
    assert decode_alarms(resp) == []


def test_decode_accepts_bare_list_and_bytes():
    assert [a.code for a in decode_alarms([0, 0, 1])] == [16]
    assert [a.code for a in decode_alarms(bytes([0, 0, 1]))] == [16]


def test_alarm_str_has_code_message_and_hint():
    s = str(Alarm.from_code(99))
    assert "99" in s and "과열" in s and "전원" in s


# -- MagicianLite -------------------------------------------------------------

def _arm(resp):
    c = FakeClient(results={"Magician.GetAlarmsState": resp})
    return MagicianLite(port="COM8", auto_connect=False, _client=c), c


def test_alarms_reads_and_decodes():
    arm, c = _arm(_state(64))
    assert [a.code for a in arm.alarms()] == [64]
    assert c.find_call("Magician.GetAlarmsState")[1] == {"portName": "COM8"}


def test_clear_alarms_does_not_touch_queue_by_default():
    """★ QueuedCmdClear 는 장치 전역 — 다른 프로그램(Robot 탭 브리지 등)의 남은 동작까지
    지운다. 실측(2026-11-24): 큐를 안 비워도 해제 뒤 이동이 정상 재개된다."""
    arm, c = _arm(_state())   # 해제 뒤 되읽기 = 깨끗
    assert arm.clear_alarms() is True
    m = c.methods_called()
    assert "Magician.ClearAllAlarmsState" in m
    assert "Magician.QueuedCmdClear" not in m and "Magician.QueuedCmdStart" not in m
    assert m[-1] == "Magician.GetAlarmsState"


def test_clear_alarms_clear_queue_opt_in():
    arm, c = _arm(_state())
    arm.cmds._last_queued = 7
    arm.clear_alarms(clear_queue=True)
    m = c.methods_called()
    i = m.index("Magician.ClearAllAlarmsState")
    assert m[i + 1:i + 3] == ["Magician.QueuedCmdClear", "Magician.QueuedCmdStart"]
    assert arm.cmds._last_queued == 0


def test_auto_clear_never_touches_queue():
    arm, c = _seq_arm([_state(34), _state()])
    arm.move_to(200, 0, 40, wait=True)
    assert "Magician.QueuedCmdClear" not in c.methods_called()


def test_clear_alarms_remaining_returns_false_and_warns_with_hint():
    arm, _ = _arm(_state(99))  # 해제 뒤에도 과열이 남음
    with pytest.warns(RuntimeWarning, match="전원"):
        assert arm.clear_alarms() is False


def test_clear_alarms_when_nothing_active_still_clears_quietly():
    arm, c = _arm(_state())
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert arm.clear_alarms() is True
    assert "Magician.ClearAllAlarmsState" in c.methods_called()


def test_check_alarms_raises_with_codes():
    arm, _ = _arm(_state(65, 99))
    with pytest.raises(DobotAlarmError) as ei:
        arm.check_alarms()
    assert ei.value.codes == [65, 99]
    assert "축 1" in str(ei.value)


def test_check_alarms_passes_when_clean():
    arm, _ = _arm(_state())
    arm.check_alarms()


def test_connect_warns_if_alarm_already_active_when_auto_off():
    c = FakeClient(results={"Magician.GetAlarmsState": _state(99)})
    with pytest.warns(RuntimeWarning, match="99"):
        MagicianLite(port="COM8", _client=c, auto_clear_alarms=False)


def test_connect_auto_clears_by_default(capsys):
    c = FakeClient(results={"Magician.GetAlarmsState": _state(34)})
    MagicianLite(port="COM8", _client=c)
    assert "Magician.ClearAllAlarmsState" in c.methods_called()


# -- 자동 해제 (auto_clear_alarms, 기본 켜짐) ------------------------------------
# 사용자 요구(2026-11-24): "경보 뜨면 수시로 해제". 모션 명령을 보내기 직전과
# wait=True 이동이 끝난 직후에 경보를 확인해, 풀 수 있는 경보면 알아서 푼다.

def _seq_arm(states, **kw):
    """GetAlarmsState 가 states 를 차례로(마지막은 계속) 돌려주는 팔."""
    seq = list(states)

    class C(FakeClient):
        def call(self, method, **params):
            if method == "Magician.GetAlarmsState":
                self.calls.append((method, params))
                return seq.pop(0) if len(seq) > 1 else seq[0]
            return super().call(method, **params)

    c = C(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                   "Magician.SetHOMECmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c, **kw)
    arm._alarm_settle = 0
    return arm, c


def test_auto_clear_before_move(capsys):
    arm, c = _seq_arm([_state(34), _state()])
    arm.move_to(200, 0, 40)
    m = c.methods_called()
    assert m.index("Magician.ClearAllAlarmsState") < m.index("Magician.SetPTPCmd")
    assert "34" in capsys.readouterr().err


def test_no_clear_when_healthy():
    arm, c = _seq_arm([_state()])
    arm.move_to(200, 0, 40)
    arm.home(wait=False)
    arm.move_relative(dz=10)
    assert "Magician.ClearAllAlarmsState" not in c.methods_called()


def test_auto_clear_after_wait_move():
    """wait=True 이동이 한계에 걸려 끝나면, 다음 줄이 막히지 않게 바로 푼다."""
    arm, c = _seq_arm([_state(), _state(34), _state()])
    arm.move_to(600, 0, 40, wait=True)
    m = c.methods_called()
    assert m.index("Magician.SetPTPCmd") < m.index("Magician.ClearAllAlarmsState")


def test_auto_clear_restart_alarm_warns_once_and_does_not_spam_clear(capsys):
    arm, c = _seq_arm([_state(99)])
    arm.move_to(200, 0, 40)
    arm.move_to(210, 0, 40)
    err = capsys.readouterr().err
    assert err.count("[99]") == 1
    assert "전원" in err


def test_auto_clear_can_be_turned_off():
    arm, c = _seq_arm([_state(34)], auto_clear_alarms=False)
    arm.move_to(200, 0, 40)
    assert "Magician.GetAlarmsState" not in c.methods_called()


def test_auto_clear_check_failure_never_blocks_motion():
    class Boom(FakeClient):
        def call(self, method, **params):
            if method == "Magician.GetAlarmsState":
                raise RuntimeError("link hiccup")
            return super().call(method, **params)

    c = Boom(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(200, 0, 40)
    assert "Magician.SetPTPCmd" in c.methods_called()


def test_pick_and_place_guards_first():
    arm, c = _seq_arm([_state(34), _state()])
    arm.pick_and_place((200, 0, 0), (200, 50, 0), z_safe=40)
    m = c.methods_called()
    assert m.index("Magician.ClearAllAlarmsState") < m.index("Magician.SetPTPCmd")
