from tests.conftest import FakeClient
from dobotkit.arm.magicianlite import MagicianLite


def _arm(**results):
    return MagicianLite(port="COM8", auto_connect=False, _client=FakeClient(results=results))


def test_move_to_sends_ptp_no_wait():
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 5}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(220, 0, 40, 0, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["x"] == 220 and p["ptpMode"] == 2 and p["portName"] == "COM8"
    assert p["isWaitForFinish"] is False


def test_move_to_wait_sends_is_wait_for_finish():
    """`wait=True` must ask DobotLink itself to block via isWaitForFinish;
    there is no more client-side queue-index polling."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 2}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(1, 2, 3, wait=True)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["isWaitForFinish"] is True
    assert "Magician.GetQueuedCmdCurrentIndex" not in c.methods_called()


def test_home_without_coords_does_not_overwrite_stored_home():
    """★ 좌표를 안 주면 홈 설정을 **건드리지 않는다** (2026-11-01 현장 보고 · 0.2.2).

    예전에는 x/y/z/r 기본값이 200,0,0,0 이어서 home() 을 부를 때마다 SetHOMEParams 로
    홈을 덮어썼다. 그래서 선생님이 코디니에서 지정한 초기 위치가 수업 중 첫 home()
    한 번에 풀렸다("설정이 유지되지 않고 풀림").
    """
    c = FakeClient(results={"Magician.SetHOMECmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.home(wait=False)
    assert c.find_call("Magician.SetHOMEParams") is None, "홈 설정을 덮어썼다"
    _, cmd_call = c.find_call("Magician.SetHOMECmd")
    assert cmd_call["isQueued"] is True
    assert cmd_call["isWaitForFinish"] is False


def test_home_with_coords_sets_home_then_homes():
    """좌표를 주면 그때는 홈을 바꾼다 — 순서도 params → cmd 여야 한다."""
    c = FakeClient(results={"Magician.SetHOMECmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.home(180, 10, 20, 0, wait=True)
    _, params_call = c.find_call("Magician.SetHOMEParams")
    assert (params_call["x"], params_call["y"], params_call["z"]) == (180, 10, 20)
    assert params_call["isQueued"] is True
    methods = c.methods_called()
    assert methods.index("Magician.SetHOMEParams") < methods.index("Magician.SetHOMECmd")
    _, cmd_call = c.find_call("Magician.SetHOMECmd")
    assert cmd_call["isWaitForFinish"] is True


def test_set_home_fills_missing_axes_from_current_pose():
    """일부 축만 주면 나머지는 **지금 자리**로 채운다 — 0 으로 덮이면 안 된다."""
    c = FakeClient(results={"Magician.GetPose": {"x": 150, "y": 40, "z": 30, "r": 5}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.set_home(z=60)
    _, p = c.find_call("Magician.SetHOMEParams")
    assert (p["x"], p["y"], p["z"], p["r"]) == (150, 40, 60, 5)


def test_context_manager_disconnects():
    c = FakeClient()
    with MagicianLite(port="COM8", auto_connect=False, _client=c) as arm:
        arm.connect()
    assert c.find_call("Magician.DisconnectDobot") is not None


def test_disconnect_stops_the_pump_immediately():
    """disconnect() must power the pump down (enable=False), immediately
    (isQueued=False), so it never keeps running after the arm is released."""
    c = FakeClient()
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.disconnect()
    _, sc = c.find_call("Magician.SetEndEffectorSuctionCup")
    assert sc["enable"] is False and sc["on"] is False
    assert sc["isQueued"] is False


def test_context_manager_stops_pump_on_exit():
    """Leaving a `with` block stops the pump (via disconnect())."""
    c = FakeClient()
    with MagicianLite(port="COM8", auto_connect=False, _client=c):
        pass
    assert c.find_call("Magician.SetEndEffectorSuctionCup") is not None


def test_high_level_pump_off_sequences_on_queue():
    """In-program arm.pump_off() queues (isQueued=True) so it runs after any
    pending suck/grip, unlike the immediate teardown stop."""
    c = FakeClient()
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.pump_off()
    _, sc = c.find_call("Magician.SetEndEffectorSuctionCup")
    assert sc["isQueued"] is True


def test_exit_swallows_disconnect_error_without_masking():
    """__exit__ must not let a disconnect() failure escape and mask teardown."""
    class Boom(FakeClient):
        def call(self, method, **params):
            if method == "Magician.DisconnectDobot":
                raise RuntimeError("disconnect boom")
            return super().call(method, **params)

    arm = MagicianLite(port="COM8", auto_connect=False, _client=Boom())
    with arm:
        pass  # no exception should propagate from __exit__


# ---------------------------------------------------------------------------
# 큐 비우기 (2026-11-01) — "집게가 작동 안 함" 의 정체
#
# move_to/suck/grip 은 모두 **큐에 넣고 바로 반환**한다(home 만 예외). 그래서
#   팔.grip(True); 팔.grip(False); 팔.pump_off()
# 같은 코드가 큐만 채우고 끝나 버리고, 뒷정리가 queue_stop() 으로 큐를 끊으면
# 집게가 아예 움직이지 않는다. 아래 테스트가 그 회귀를 막는다.
# ---------------------------------------------------------------------------

def test_pump_off_waits_for_queued_commands_by_default():
    """pump_off() 는 앞에 넣은 동작이 끝난 뒤에 펌프를 끈다."""
    c = FakeClient(results={
        "Magician.SetEndEffectorGripper": {"queuedCmdIndex": 7},
        # 처음엔 아직 5번째를 실행 중 → 그 다음엔 7번까지 끝났다고 답한다.
        "Magician.GetQueuedCmdCurrentIndex": [{"queuedCmdIndex": 5}, {"queuedCmdIndex": 7}],
    })
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.grip(True)
    arm.pump_off()
    methods = c.methods_called()
    assert "Magician.GetQueuedCmdCurrentIndex" in methods, "큐를 기다리지 않았다"
    # 펌프 끄기는 큐를 확인한 **뒤에** 나가야 한다.
    assert methods.index("Magician.GetQueuedCmdCurrentIndex") < methods.index(
        "Magician.SetEndEffectorSuctionCup"
    ) or "Magician.SetEndEffectorSuctionCup" not in methods


def test_pump_off_wait_false_cuts_immediately():
    """비상정지 경로는 기다리면 안 된다 — 정지 버튼이 먹지 않게 된다."""
    c = FakeClient(results={"Magician.SetEndEffectorGripper": {"queuedCmdIndex": 7}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.grip(True, wait=False)
    arm.pump_off(wait=False)
    assert "Magician.GetQueuedCmdCurrentIndex" not in c.methods_called()


def test_grip_wait_true_drains_queue():
    c = FakeClient(results={
        "Magician.SetEndEffectorGripper": {"queuedCmdIndex": 3},
        "Magician.GetQueuedCmdCurrentIndex": {"queuedCmdIndex": 3},
    })
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.grip(True, wait=True)
    assert "Magician.GetQueuedCmdCurrentIndex" in c.methods_called()


def test_exit_drains_before_queue_stop_on_success():
    """정상 종료면 큐를 비우고 나서 멈춘다(안 그러면 마지막 동작이 잘린다)."""
    c = FakeClient(results={
        "Magician.SetPTPCmd": {"queuedCmdIndex": 4},
        "Magician.GetQueuedCmdCurrentIndex": {"queuedCmdIndex": 4},
    })
    with MagicianLite(port="COM8", auto_connect=False, _client=c) as arm:
        arm.move_to(200, 0, 40)
    methods = c.methods_called()
    assert "Magician.GetQueuedCmdCurrentIndex" in methods
    assert methods.index("Magician.GetQueuedCmdCurrentIndex") < methods.index(
        "Magician.QueuedCmdStop"
    )


def test_exit_on_exception_does_not_wait():
    """예외로 빠져나갈 때는 기다리지 않고 바로 멈춘다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 4}})
    try:
        with MagicianLite(port="COM8", auto_connect=False, _client=c) as arm:
            arm.move_to(200, 0, 40)
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert "Magician.GetQueuedCmdCurrentIndex" not in c.methods_called()


def test_wait_returns_true_when_nothing_queued():
    c = FakeClient()
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    assert arm.wait() is True
    assert "Magician.GetQueuedCmdCurrentIndex" not in c.methods_called()


def test_wait_times_out_without_hanging():
    c = FakeClient(results={
        "Magician.SetPTPCmd": {"queuedCmdIndex": 9},
        "Magician.GetQueuedCmdCurrentIndex": {"queuedCmdIndex": 1},   # 영원히 1
    })
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(1, 2, 3)
    assert arm.wait(timeout=0.2) is False


def test_auto_port_prefers_the_arm_not_the_first_entry():
    """교실 PC 에 여러 장치가 꽂혀 있어도 팔을 고른다."""
    # FakeClient 의 results 는 2개 이상 리스트를 "한 번에 하나씩" 꺼내므로,
    # 목록 자체를 돌려주려면 기본 result 를 쓴다.
    c = FakeClient(result=[
        {"portName": "COM3", "deviceName": "MagicBox"},
        {"portName": "COM9", "deviceName": "MagicianLite"},
    ])
    arm = MagicianLite(port="auto", auto_connect=False, _client=c)
    arm.connect()
    assert arm.cmds.port_name == "COM9"


def test_pick_port_skips_bluetooth_serial_links():
    """★ 2026-11-24 실측: 이 PC 의 SearchDobot 은 Bluetooth 직렬 링크 7개 + 'USB 직렬 장치'(팔)
    를 돌려주는데, 이름으로 못 가리면 ports[0](=Bluetooth COM10)을 골라 연결에 실패했다."""
    from dobotkit.arm.magicianlite import _pick_port
    ports = [
        {"description": "표준 Bluetooth에서 직렬 링크", "portName": "COM10"},
        {"description": "USB 직렬 장치", "portName": "COM12"},
        {"description": "표준 Bluetooth에서 직렬 링크", "portName": "COM13"},
    ]
    assert _pick_port(ports) == "COM12"


def test_pick_port_all_bluetooth_falls_back_to_first():
    from dobotkit.arm.magicianlite import _pick_port
    assert _pick_port([{"description": "Bluetooth link", "portName": "COM3"}]) == "COM3"


# ---- 좌표계 통일 (apply_frame / set_right_angle_home / frame_report) -------
#
# 2026-12-08 2호기(DT1524100561)에서 확인: 직각 홈의 직교 좌표는 **기기마다 다르다**
# (1호기 x=239.2156 / 2호기 x=240.7702, 펌웨어는 둘 다 2.0.8). 그래서 연결할 때
# 공통 상수로 홈을 덮어쓰면 그 기기의 관절이 직각이 아니게 된다.

def test_apply_frame_does_not_touch_home():
    """★ 연결할 때 홈을 **건드리지 않는다** — 직각 홈값은 기기마다 다르다."""
    c = FakeClient(results={"Magician.GetEndEffectorType": {"type": 1},
                            "Magician.GetHOMEParams": {"x": 200.0, "y": 0, "z": 0, "r": 0}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.apply_frame()
    assert c.find_call("Magician.SetHOMEParams") is None, "홈을 덮어썼다"
    _, p = c.find_call("Magician.SetLostStepValue")
    assert p["value"] == 8.0


def test_apply_frame_leaves_gripper_type_alone():
    """★ 1(흡착)·2(집게)는 공구 길이가 같다 — 집게 기기에 흡착이라고 적지 않는다.

    2026-12-08 집게가 달린 2호기(DT1524100561)에서 1↔2 를 왕복시키며 확인:
    GetHOMEParams.x 가 **+0.0000** 으로 꿈쩍도 하지 않는다.
    """
    for t in (1, 2):
        c = FakeClient(results={"Magician.GetEndEffectorType": {"type": t},
                                "Magician.GetHOMEParams": {"x": 240.7702, "y": 0,
                                                           "z": 150.5386, "r": 0}})
        arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
        arm.apply_frame()
        assert c.find_call("Magician.SetEndEffectorType") is None, \
            f"type={t} 는 길이가 맞는데 덮어썼다"


def test_apply_frame_fixes_wrong_length_type():
    """0·3·4·5 는 공구 길이가 틀리다 — 그때만 고친다."""
    for t in (0, 3, 4, 5):
        # 되읽기는 고쳐진 값이 나와야 하므로 한 번만 틀린 값을 주는 큐로 둔다.
        c = FakeClient(results={"Magician.GetEndEffectorType": [{"type": t}, {"type": 1}],
                                "Magician.GetHOMEParams": {"x": 185.54, "y": 0,
                                                           "z": 0, "r": 0}})
        arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
        arm.apply_frame()
        _, p = c.find_call("Magician.SetEndEffectorType")
        assert p["type"] == 1, f"type={t} 를 고치지 않았다"


def test_set_right_angle_home_measures_then_writes():
    """관절 0° 로 보내 **그 기기에서 읽은** 좌표를 홈으로 기록한다."""
    pose = {"x": 240.7702, "y": 0.0, "z": 150.5386, "r": 0.0,
            "jointAngle": [0, 0, 0, 0]}
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetPose": pose,
                            "Magician.GetHOMEParams": pose})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    out = arm.set_right_angle_home()
    _, ptp = c.find_call("Magician.SetPTPCmd")
    assert ptp["ptpMode"] == 4, "관절공간 이동(MOVJ_ANGLE)이 아니다"
    assert (ptp["x"], ptp["y"], ptp["z"], ptp["r"]) == (0, 0, 0, 0)
    _, home = c.find_call("Magician.SetHOMEParams")
    assert abs(home["x"] - 240.7702) < 1e-6 and abs(home["z"] - 150.5386) < 1e-6
    assert out["measured"] == (240.7702, 0.0, 150.5386, 0.0)


def test_frame_report_accepts_either_unit():
    """기기별 직각 홈이 달라도 둘 다 표준으로 판정해야 한다."""
    # 1호기(흡착) / 2호기(집게) — 공구 종류도 길이가 맞는 둘 중 아무거나 괜찮다.
    for (x, z), etype in (((239.2156, 149.3978), 1), ((240.7702, 150.5386), 2)):
        c = FakeClient(results={"Magician.GetEndEffectorType": {"type": etype},
                                "Magician.GetHOMEParams": {"x": x, "y": 0, "z": z, "r": 0}})
        arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
        r = arm.frame_report()
        assert r["standard"] is True, f"x={x} z={z} type={etype} 를 비표준으로 봤다"


def test_frame_report_flags_factory_home_and_wrong_type():
    c = FakeClient(results={"Magician.GetEndEffectorType": {"type": 1},
                            "Magician.GetHOMEParams": {"x": 200.0, "y": 0, "z": 0.0, "r": 0}})
    r = MagicianLite(port="COM8", auto_connect=False, _client=c).frame_report()
    assert r["standard"] is False and r["type_ok"] is True and r["home_ok"] is False

    c = FakeClient(results={"Magician.GetEndEffectorType": {"type": 3},
                            "Magician.GetHOMEParams": {"x": 240.7702, "y": 0, "z": 150.5386, "r": 0}})
    r = MagicianLite(port="COM8", auto_connect=False, _client=c).frame_report()
    assert r["standard"] is False and r["type_ok"] is False
