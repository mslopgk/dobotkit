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


# ---- 바닥 하한 (z_floor) -----------------------------------------------------
#
# 2026-12-08 현장 최우선 요구: z 를 과하게 내리면 팔이 책상을 밀고 **본체가 들린다**
# (고장 우려). 베이스가 바로 그 책상에 앉아 있으니 책상면은 로봇 좌표에서 고정된
# 높이이고, 검증된 M1 픽앤플레이스가 z=0 에서 집는다 → z=0 이 작업면이다.
# 예외를 던지지 않고 **잘라낸다** — 제스처 조종이 move_relative(0,0,-15) 를 손짓마다
# 반복하므로 예외를 던지면 수업이 멈춘다.

def test_move_to_clamps_below_floor():
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(200, 0, -50, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == 0.0, "바닥 아래로 내려보냈다"


def test_move_to_keeps_z_at_and_above_floor():
    for z in (0, 0.5, 40):
        c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
        arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
        arm.move_to(200, 0, z, wait=False)
        _, p = c.find_call("Magician.SetPTPCmd")
        assert p["z"] == z, f"z={z} 를 건드렸다"


def test_move_relative_down_is_limited_by_floor():
    """★ 제스처 조종이 바로 이 경로다 — 내려가는 양을 바닥까지로 줄인다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetPose": {"x": 200, "y": 0, "z": 10, "r": 0,
                                                 "jointAngle": [0, 0, 0, 0]}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_relative(0, 0, -15, wait=False)      # 10 → -5 가 될 것을 10 → 0 으로
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -10.0, f"내려가는 양을 안 줄였다: dz={p['z']}"


def test_move_relative_at_floor_sends_nothing_when_only_down():
    """이미 바닥인데 '내려가기만' 하는 명령이면 아무 것도 보내지 않는다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetPose": {"x": 200, "y": 0, "z": 0, "r": 0,
                                                 "jointAngle": [0, 0, 0, 0]}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    assert arm.move_relative(0, 0, -15, wait=False) is None
    assert c.find_call("Magician.SetPTPCmd") is None, "바닥에서 또 내려보냈다"


def test_move_relative_at_floor_still_moves_sideways():
    """바닥이어도 수평 성분은 살린다 — 제스처로 옆으로는 갈 수 있어야 한다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetPose": {"x": 200, "y": 0, "z": 0, "r": 0,
                                                 "jointAngle": [0, 0, 0, 0]}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_relative(0, -15, -15, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["y"] == -15 and p["z"] == 0.0


def test_move_relative_up_does_not_read_pose():
    """올라가는 이동은 지금 높이를 읽지 않는다 — 제스처 반응이 느려지지 않게."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_relative(0, 0, 15, wait=False)
    assert "Magician.GetPose" not in c.methods_called()


def test_pick_and_place_clamps_all_three_heights():
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.pick_and_place((200, 0, -20), (180, 50, -30), z_safe=-5)
    zs = [p["z"] for _, p in [(m, pp) for m, pp in c.calls if m == "Magician.SetPTPCmd"]]
    assert all(z >= 0.0 for z in zs), f"바닥 아래 높이가 나갔다: {zs}"


def test_home_with_coords_clamps_z():
    c = FakeClient(results={"Magician.SetHOMECmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.home(200, 0, -40, 0, wait=False)
    _, p = c.find_call("Magician.SetHOMEParams")
    assert p["z"] == 0.0, "홈을 바닥 아래로 넣었다"


def test_z_floor_can_be_raised_for_a_mat_and_disabled():
    # 매트를 깔았으면 그 두께만큼 올린다.
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c, z_floor=5)
    arm.move_to(200, 0, 2, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == 5.0

    # None 이면 검사하지 않는다(책상이 아닌 곳에 세웠을 때만).
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c, z_floor=None)
    arm.move_to(200, 0, -50, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -50


# ---- 공구별 바닥 하한 (2026-12-09 1호기 실측으로 확정) ----------------------
#
# 컨트롤러는 흡착컵과 집게를 둘 다 93.00mm 로 계산하지만 실제 길이가 다르다. 그래서
# '명령 z 가 얼마일 때 공구 끝이 책상에 닿는가' 가 공구마다 다르다:
#   집게(type 2)   0   — M1 실측 2026-11-27 (매트 위)
#   흡착(type 1) -50   — 1호기 실측 2026-12-09, x=230 에서 ±1mm
# 흡착에 하한 0 을 걸면 작업면보다 50mm 위에서 막혀 **집기가 아예 안 된다.**

def test_z_floor_auto_picks_suction_floor():
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(230, 0, -40, wait=False)           # 흡착 작업면 위 → 통과해야 한다
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -40, "흡착인데 -40 을 막았다 — 집기가 안 된다"
    assert arm.z_floor == -50.0


def test_z_floor_auto_picks_gripper_floor():
    """집게 바닥은 -50 이다.

    ★ 2026-12-16 에 0.0 에서 내렸다. 이 테스트는 원래 "집게인데 -40 을 통과시켰다"
    고 단언했는데, **그 단언이 틀렸다.** A2 틱택토는 집게로 -47 까지 내려가야 블록을
    집고, h1_1대_집게_카메라자리 는 -17 이다. 집게 0 은 M1 리그(매트 위)에서 잰
    값 하나였을 뿐인데 그것을 모든 집게에 일반화해서, 두 수업을 막고 있었다.
    """
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 2}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(230, 0, -40, wait=False)           # 집게로 블록 집는 높이 → 통과해야 한다
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -40.0, "집게 -40 이 잘렸다 — A2 틱택토가 블록을 못 집는다"
    assert arm.z_floor == -50.0


def test_gripper_floor_still_blocks_runaway_descent():
    """바닥의 진짜 목적은 **파고드는 것**을 막는 것이다 — 그건 -50 에서도 막힌다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 2}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(230, 0, -200, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -50.0, "제스처 조종이 -200 까지 파고드는 것을 못 막았다"


def test_floor_is_deep_enough_for_every_lesson_pick_height():
    """수업 예제가 쓰는 집는 높이가 바닥보다 얕아야 한다.

    ★ 이 검사가 없어서 A2 틱택토가 현장에서 막혔다(예제 -47 vs 바닥 0). 예제의
    집는 높이는 **그 리그에서 잰 값**이므로, 라이브러리 기본 바닥이 그보다 얕으면
    수업이 통째로 죽는다. 새 리그·새 예제가 생기면 여기 값을 더해라.
    """
    from dobotkit.arm.magicianlite import Z_FLOOR_BY_TOOL
    SUCTION, GRIPPER = 1, 2
    # (수업, 공구, 그 리그에서 잰 집는 높이)
    LESSON_PICK_Z = [
        ("a2_카메라_틱택토", GRIPPER, -47.0),
        ("h1_1대_집게_카메라자리", GRIPPER, -17.0),
        ("h1_1대_흡착_카메라자리", SUCTION, -47.0),
        ("M1 픽앤플레이스(매트 위)", GRIPPER, 0.0),
    ]
    for lesson, tool, pick_z in LESSON_PICK_Z:
        floor = Z_FLOOR_BY_TOOL[tool]
        assert pick_z >= floor, (
            f"{lesson} 는 z={pick_z} 로 내려가야 하는데 바닥이 {floor} 다 — 잘려서 못 집는다")


def test_z_floor_auto_falls_back_safely_when_tool_unreadable():
    """공구를 못 읽으면 **안전한 쪽**(높은 쪽)으로 간다 — 집기가 안 되는 게 낫다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 7}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_to(230, 0, -40, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == 0.0
    assert arm.z_floor == 0.0


def test_explicit_z_floor_beats_auto():
    """매트를 깔았을 때처럼 직접 준 값이 공구 표보다 우선한다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 1}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c, z_floor=-47)
    arm.move_to(230, 0, -50, wait=False)
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -47.0
    assert "Magician.GetEndEffectorType" not in c.methods_called(), \
        "직접 값을 줬는데 공구를 읽었다"


def test_suction_relative_descent_stops_at_suction_floor():
    """★ 제스처 조종 + 흡착 — 하한이 -50 이어야 바닥까지 내려갈 수 있다."""
    c = FakeClient(results={"Magician.SetPTPCmd": {"queuedCmdIndex": 1},
                            "Magician.GetEndEffectorType": {"type": 1},
                            "Magician.GetPose": {"x": 230, "y": 0, "z": -45, "r": 0,
                                                 "jointAngle": [0, 0, 0, 0]}})
    arm = MagicianLite(port="COM8", auto_connect=False, _client=c)
    arm.move_relative(0, 0, -15, wait=False)       # -45 → -60 이 될 것을 -50 까지만
    _, p = c.find_call("Magician.SetPTPCmd")
    assert p["z"] == -5.0, f"흡착 하한까지 못 내려갔다: dz={p['z']}"
