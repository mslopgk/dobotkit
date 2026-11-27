"""이동 속도 — set_speed(percent) / get_speed() / 연결 시 기본 속도.

실측(2026-11-24, COM12, 80mm 이동 시간)으로 확인한 Lite 속도 모델:
    실제 속도 = 절대값(PTPCoordinate/PTPJoint) × PTPCommon 비율% × ArmSpeedRatio(type 1)%
ArmSpeedRatio type 1 = DobotLab '속도 %' 블록. type 0 은 PTP 이동에 영향 없음.
예전 set_speed(v, a) 는 v 를 비율(%)과 절대값(mm/s) 양쪽에 넣어서 set_speed(50,50) 이
50mm/s × 50% ≈ 25mm/s 가 되는 등 숫자가 사실상 제곱으로 먹었다.
"""
import pytest

from tests.conftest import FakeClient
from dobotkit.arm.magicianlite import MagicianLite
from dobotkit.exceptions import DobotValueError


def _arm(**kw):
    c = FakeClient()
    return MagicianLite(port="COM8", auto_connect=False, _client=c, **kw), c


def _p(c, method):
    hit = c.find_call("Magician." + method)
    assert hit, f"{method} 를 안 보냄"
    return hit[1]


def test_set_speed_percent_sets_ratios_and_fixes_absolutes():
    arm, c = _arm()
    arm.set_speed(40)
    assert _p(c, "SetPTPCommonParams")["velocityRatio"] == 40
    assert _p(c, "SetPTPCommonParams")["accelerationRatio"] == 40
    # 절대값은 공장 기본값으로 고정 — 퍼센트만으로 속도가 정해지게
    co = _p(c, "SetPTPCoordinateParams")
    assert (co["xyzVelocity"], co["xyzAcceleration"]) == (300, 400)
    jo = _p(c, "SetPTPJointParams")
    assert jo["velocity"][0] == 300 and jo["acceleration"][0] == 400
    # DobotLab 속도 블록(전체 비율)이 남긴 값에 휘둘리지 않게 100% 로
    ar = _p(c, "SetArmSpeedRatio")
    assert (ar["type"], ar["value"]) == (1, 100)


def test_set_speed_separate_acceleration():
    arm, c = _arm()
    arm.set_speed(80, 30)
    p = _p(c, "SetPTPCommonParams")
    assert (p["velocityRatio"], p["accelerationRatio"]) == (80, 30)


def test_legacy_two_arg_call_is_now_percent_not_mm_per_s():
    """예전 set_speed(50, 50) 은 xyzVelocity=50(mm/s) 를 보냈다 — 이제는 절대값을 안 줄인다."""
    arm, c = _arm()
    arm.set_speed(50, 50)
    assert _p(c, "SetPTPCoordinateParams")["xyzVelocity"] == 300


@pytest.mark.parametrize("bad", [0, -5, 101, 150])
def test_set_speed_out_of_range(bad):
    arm, _ = _arm()
    with pytest.raises(DobotValueError):
        arm.set_speed(bad)


def test_get_speed_reports_effective_percent():
    c = FakeClient(results={
        "Magician.GetPTPCommonParams": {"velocityRatio": 50, "accelerationRatio": 40},
        "Magician.GetArmSpeedRatio": {"type": 1, "value": 50},
        "Magician.GetPTPCoordinateParams": {"xyzVelocity": 300, "xyzAcceleration": 400,
                                            "rVelocity": 200, "rAcceleration": 200},
    })
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    s = arm.get_speed()
    assert s["percent"] == 25            # 50% × 50%
    assert s["acceleration"] == 40
    assert s["xyz_mm_s"] == 75           # 300 × 25%
    assert _p(c, "GetArmSpeedRatio") == {"type": 1, "portName": "COM8"}


def test_connect_applies_default_speed_50():
    arm, c = _arm()
    arm.connect()
    assert _p(c, "SetPTPCommonParams")["velocityRatio"] == 50


def test_connect_speed_option_and_none_keeps_controller_value():
    arm, c = _arm(speed=30)
    arm.connect()
    assert _p(c, "SetPTPCommonParams")["velocityRatio"] == 30
    arm2, c2 = _arm(speed=None)
    arm2.connect()
    assert c2.find_call("Magician.SetPTPCommonParams") is None


def test_legacy_velocity_keyword_still_works():
    arm, c = _arm()
    arm.set_speed(velocity=100, acceleration=100)
    assert _p(c, "SetPTPCommonParams")["velocityRatio"] == 100
