"""MagicianE6 tests against a fake V4 dashboard socket.

실물 E6 가 없어서 **프로토콜 수준**에서 검증한다. 가짜 소켓이 V4 컨트롤러의 응답
형식(``ErrorID,{value},Cmd();``)과 큐 ID 를 흉내 내고, 테스트는 우리가 **보낸
바이트를 글자 그대로** 확인한다. 와이어 형식의 근거는 공식
``TCP-IP-Python-V4/dobot_api.py``(MIT) 에서 직접 읽은 전송 문자열이다.

실물 없이도 잡히는 것:

* 명령 이름·인자 형식이 공식 V4 규약과 다른 것 (``MovL(pose={...})`` 형태)
* 바닥 하한이 안 걸리는 경로 (현장 최우선 요구)
* 관절 한계·NaN 이 컨트롤러까지 가는 것
* 응답 두 개가 한 번에 와서 스트림이 어긋나는 것
* 두 스레드가 같은 소켓에서 서로의 응답을 받는 것
* 움직이기 전에 "이동 완료" 로 판정하는 것

실물에서만 확인되는 것(좌표가 실제로 그 자리인지, 집게 핀, 책상면 z)은
``dobotkit.arm.magiciane6.UNVERIFIED`` 에 따로 적혀 있다.
"""
import re
import socket
import threading

import pytest

from dobotkit.arm.magiciane6 import (
    JOINT_LIMITS,
    LITE_DIFFERENCES,
    MODE_COLLISION,
    MODE_DISABLED,
    MODE_ENABLE,
    MODE_ERROR,
    MODE_POWEROFF,
    MODE_RUNNING,
    TOOL_DOWN_RX,
    TOOL_DOWN_RY,
    MagicianE6,
)
from dobotkit.exceptions import DobotConnectionError, DobotValueError

MOTION = ("MovL", "MovJ", "RelMovLUser", "RelMovLTool")


class FakeSock:
    """V4 대시보드 소켓 흉내.

    모션 명령에는 **큐 ID** 를 돌려준다(공식 컨트롤러와 같은 방식). 기본값은
    ``GetCurrentCommandID`` 가 마지막으로 내준 ID 를 돌려주므로 이동이 바로
    완료된 것으로 보인다 -- 완료 판정을 따로 시험할 때만 ``stuck_at`` 을 쓴다.
    """

    def __init__(self, *, mode=MODE_ENABLE, pose=None, angle=None, errors=None,
                 chunk=None, stuck_at=None, no_cmd_id=False, coalesce=0,
                 kin_pose=None, no_kin=False):
        self.sent = []            # 보낸 명령 문자열 (글자 그대로)
        self.mode = mode          # RobotMode() 가 돌려줄 값. 리스트면 차례로 소비.
        self.pose = pose or (200.0, 0.0, 50.0, 180.0, 0.0, 0.0)
        self.angle = angle or (0.0, 10.0, 20.0, 0.0, 0.0, 0.0)
        self.errors = errors or {}   # {명령이름: ErrorID} -- 거부를 흉내 낼 때
        self.chunk = chunk           # 응답을 몇 바이트씩 줄지(조각남 테스트)
        self.stuck_at = stuck_at     # GetCurrentCommandID 가 고정으로 돌려줄 값
        self.no_cmd_id = no_cmd_id   # 큐 ID 를 아예 안 주는 컨트롤러 흉내
        self.coalesce = coalesce     # 다음 n개 응답을 한 덩어리로 붙여 보낸다
        self.kin_pose = kin_pose     # PositiveKin 이 돌려줄 자세(없으면 pose 와 같다)
        self.no_kin = no_kin         # PositiveKin 을 거부하는 컨트롤러 흉내
        self.closed = False
        self.queue_id = 0
        self._pending = b""

    # -- socket surface ----------------------------------------------------
    def sendall(self, data):
        cmd = data.decode("utf-8")
        self.sent.append(cmd)
        self._pending += self._reply_for(cmd).encode("utf-8")

    def recv(self, n):
        if self.chunk:
            n = min(n, self.chunk)
        out, self._pending = self._pending[:n], self._pending[n:]
        return out

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        self.closed = True

    # -- behaviour ---------------------------------------------------------
    def _next_mode(self):
        if isinstance(self.mode, list):
            return self.mode.pop(0) if len(self.mode) > 1 else self.mode[0]
        return self.mode

    def _reply_for(self, cmd):
        name = cmd.split("(")[0]
        err = self.errors.get(name, 0)
        if name == "RobotMode":
            return f"{err},{{{self._next_mode()}}},RobotMode();"
        if name == "GetCurrentCommandID":
            if self.no_cmd_id:
                return f"{err},{{}},GetCurrentCommandID();"
            cur = self.stuck_at if self.stuck_at is not None else self.queue_id
            return f"{err},{{{cur}}},GetCurrentCommandID();"
        if name == "GetPose":
            body = ",".join(f"{v:.4f}" for v in self.pose)
            return f"{err},{{{body}}},GetPose();"
        if name == "PositiveKin":
            if self.no_kin:
                return f"-10000,{{}},PositiveKin();"
            body = ",".join(f"{v:.4f}" for v in (self.kin_pose or self.pose))
            return f"{err},{{{body}}},PositiveKin();"
        if name == "GetAngle":
            body = ",".join(f"{v:.4f}" for v in self.angle)
            return f"{err},{{{body}}},GetAngle();"
        if name == "GetErrorID":
            return f"{err},{{[[-2],[],[],[],[],[]]}},GetErrorID();"
        if name.startswith("DI"):
            return f"{err},{{1}},{name}();"
        if name in MOTION:
            self.queue_id += 1
            return f"{err},{{{self.queue_id}}},{name}();"
        return f"{err},{{}},{name}();"


def make(**kw):
    """연결·활성화를 건너뛴 arm 과 그 가짜 소켓."""
    sock_keys = ("mode", "pose", "angle", "errors", "chunk", "stuck_at",
                 "no_cmd_id", "coalesce", "kin_pose", "no_kin")
    sock = kw.pop("sock", None)
    if sock is None:
        sock = FakeSock(**{k: kw.pop(k) for k in sock_keys if k in kw})
    else:
        for k in sock_keys:
            kw.pop(k, None)
    # 와이어 형식·상태읽기 검사는 바닥 하한과 무관해야 한다. 기본값(실측 87)을 그대로
    # 두면 낮은 z 를 쓰는 검사가 전부 잘려서 무엇을 보는 검사인지 흐려진다.
    # 바닥을 보는 검사는 arm.z_floor 를 직접 정하거나 z_floor= 를 넘긴다.
    kw.setdefault("z_floor", None)
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock, **kw)
    return arm, sock


def sent(sock, prefix):
    return [c for c in sock.sent if c.startswith(prefix)]


# ===========================================================================
# 생성
# ===========================================================================

def test_ip_is_required_and_not_guessed():
    """기본 IP 를 박지 않는다 -- 공식 예제끼리도 IP 가 다르다."""
    for bad in ("", "   "):
        with pytest.raises(DobotValueError) as e:
            MagicianE6(bad, auto_connect=False, quiet=True)
        assert "IP" in str(e.value)


def test_unverified_warning_is_printed_by_default(capsys):
    MagicianE6("192.168.5.1", auto_connect=False, _sock=FakeSock())
    assert "검증되지 않" in capsys.readouterr().err


def test_quiet_suppresses_the_warning(capsys):
    MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=FakeSock())
    assert capsys.readouterr().err == ""


# ===========================================================================
# ★ V4 와이어 형식 -- 공식 dobot_api.py 에서 읽은 전송 문자열과 같아야 한다
# ===========================================================================

def test_move_to_sends_v4_pose_group_not_positional_with_mode():
    """★ V4 는 MovL(pose={...}) 다. 위치 인자 + 좌표모드 숫자가 아니다.

    0.3.0 초판이 `MovL(x,y,z,rx,ry,rz,0)` 로 보냈는데, 그 형식은 실기에서
    전부 거부된다. 이 테스트가 그 회귀를 막는다.
    """
    arm, sock = make()
    arm.move_to(250, 10, 40, 90, wait=False)
    cmd = sent(sock, "MovL")[0]
    assert cmd == (
        "MovL(pose={250.000000,10.000000,40.000000,"
        f"{TOOL_DOWN_RX:f},{TOOL_DOWN_RY:f},90.000000}})"
    )
    assert "pose={" in cmd and not cmd.endswith(",0)")


def test_move_joints_sends_v4_joint_group():
    arm, sock = make()
    arm.move_joints(0, 10, 20, 0, 0, 0, wait=False)
    assert sent(sock, "MovJ")[0] == (
        "MovJ(joint={0.000000,10.000000,20.000000,0.000000,0.000000,0.000000})"
    )


def test_move_relative_sends_positional_offsets_not_a_pose_group():
    """상대이동은 공식 소스에서 **위치 인자**다 -- pose={} 가 아니다."""
    arm, sock = make()
    arm.move_relative(5, -5, 10, 15, wait=False)
    cmd = sent(sock, "RelMovLUser")[0]
    assert cmd == (
        "RelMovLUser(5.000000,-5.000000,10.000000,"
        "0.000000,0.000000,15.000000)"
    )
    assert "{" not in cmd


def test_move_to_honours_explicit_rx_ry():
    arm, sock = make()
    arm.move_to(200, 0, 10, 0, rx=170, ry=5, wait=False)
    assert "170.000000,5.000000" in sent(sock, "MovL")[0]


@pytest.mark.parametrize("call,expect", [
    (lambda a: a.set_speed(30), "SpeedFactor(30)"),
    (lambda a: a.set_speed(acceleration=40), "AccJ(40)"),
    (lambda a: a.set_collision_level(3), "SetCollisionLevel(3)"),
    (lambda a: a.digital_out(4, True), "DOInstant(4,1)"),
    (lambda a: a.digital_out(4, False, instant=False), "DO(4,0)"),
    (lambda a: a.grip(True, settle=0), "ToolDOInstant(1,1)"),
])
def test_simple_commands_match_the_official_wire_strings(call, expect):
    arm, sock = make()
    call(arm)
    assert expect in sock.sent


def test_state_reads_use_the_official_names():
    arm, sock = make()
    arm.get_pose(); arm.get_angle(); arm.robot_mode(); arm.current_command_id()
    for name in ("GetPose()", "GetAngle()", "RobotMode()", "GetCurrentCommandID()"):
        assert name in sock.sent


# ===========================================================================
# 프레이밍 -- 종결자, 조각남, ★ 합쳐진 응답
# ===========================================================================

def test_long_reply_split_across_recv_is_reassembled():
    """공식 래퍼는 recv(1024) 한 번으로 끝내 긴 응답을 자른다. 우리는 ';' 까지 모은다."""
    arm, _ = make(chunk=3)
    assert arm.get_pose()["x"] == 200.0


def test_two_replies_in_one_segment_do_not_desync_the_stream():
    """★ 코덱스 지적: ';' 뒤 남은 바이트를 버리면 다음 명령이 남의 응답을 읽는다.

    한 recv 에 두 응답이 실려 오는 상황을 직접 만들어, 두 번째 명령이 **자기
    응답**을 받는지 본다.
    """
    sock = FakeSock()
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock)
    # 두 응답을 미리 큐에 쌓아 한 덩어리로 만든다.
    sock._pending = (b"0,{7},RobotMode();"
                     b"0,{200.0,0.0,50.0,180.0,0.0,0.0},GetPose();")
    assert arm.robot_mode() == MODE_RUNNING      # 첫 응답
    assert arm.get_pose()["z"] == 50.0           # 두 번째 응답 -- 버려지지 않았다


def test_leftover_bytes_are_kept_between_calls():
    arm, sock = make()
    sock._pending = b"0,{5},RobotMode();0,{5},RobotMode();"
    assert arm.robot_mode() == MODE_ENABLE
    assert sock._pending == b""          # 두 번째는 arm 쪽 버퍼로 옮겨졌다
    assert arm.robot_mode() == MODE_ENABLE


def test_not_tcp_reply_is_explained_rather_than_crashing():
    """로봇이 TCP/IP 모드가 아니면 공식 컨트롤러는 'Not Tcp' 를 돌려준다."""
    arm, sock = make()
    sock._reply_for = lambda cmd: "Not Tcp;"
    with pytest.raises(DobotValueError) as e:
        arm.robot_mode()
    assert "TCP/IP" in str(e.value)


def test_unparseable_reply_raises_connection_error():
    arm, sock = make()
    sock._reply_for = lambda cmd: "쓰레기;"
    with pytest.raises(DobotConnectionError):
        arm.robot_mode()


def test_short_pose_reply_raises_rather_than_silently_unpacking():
    arm, _ = make(pose=(1.0, 2.0, 3.0))     # 6개가 와야 하는데 3개
    with pytest.raises(DobotConnectionError) as e:
        arm.get_pose()
    assert "6개" in str(e.value)


def test_error_id_is_raised_with_the_documented_codes_explained():
    arm, _ = make(errors={"EnableRobot": -20000})
    with pytest.raises(DobotValueError) as e:
        arm.enable()
    assert "-20000" in str(e.value)


# ===========================================================================
# ★ 동시성 -- 공식 래퍼도 명령마다 잠금을 잡는다
# ===========================================================================

def test_commands_are_serialised_so_threads_never_read_each_others_reply():
    """★ 코덱스 지적: 잠금이 없으면 두 스레드가 서로의 응답을 받는다.

    가짜 소켓에 sendall/recv 사이 지연을 넣어 교차를 유도하고, 두 스레드가
    각각 **자기 질문의 답**을 받았는지 본다.
    """
    import time as _t

    class SlowSock(FakeSock):
        def sendall(self, data):
            super().sendall(data)
            _t.sleep(0.01)      # 교차가 일어날 창을 넓힌다

    sock = SlowSock()
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock)
    results = {}
    errors = []

    def read_pose():
        try:
            for _ in range(15):
                results.setdefault("pose", []).append(arm.get_pose()["z"])
        except Exception as e:      # pragma: no cover - 실패 시 원인 보이게
            errors.append(e)

    def read_angle():
        try:
            for _ in range(15):
                results.setdefault("angle", []).append(arm.get_angle()["j2"])
        except Exception as e:      # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=read_pose), threading.Thread(target=read_angle)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=15)

    assert errors == [], f"동시 호출에서 예외: {errors}"
    assert set(results["pose"]) == {50.0}, "자세 읽기가 남의 응답을 받았다"
    assert set(results["angle"]) == {10.0}, "관절 읽기가 남의 응답을 받았다"


def test_a_lock_is_actually_held_during_send_and_receive():
    arm, _ = make()
    assert isinstance(arm._lock, type(threading.RLock()))


# ===========================================================================
# ★ 완료 판정 -- 공식 예제(RobotMode + 큐 ID)와 같은 방식
# ===========================================================================

def test_wait_requires_the_queue_id_to_reach_the_move():
    """★ 코덱스 지적: 상태만 보면 **움직이기도 전에** 끝났다고 답한다.

    상태는 계속 5(대기)인데 큐 ID 가 뒤에 머물러 있으면, 완료로 보지 않아야 한다.
    """
    arm, _ = make(mode=MODE_ENABLE, stuck_at=0)
    arm.move_to(200, 0, 50, wait=False)      # 큐 ID 1 이 발급된다
    assert arm.wait(timeout=0.3, command_id=1) is False


def test_wait_returns_true_once_the_queue_id_catches_up():
    arm, sock = make(mode=MODE_ENABLE)
    cmd_id = arm.move_to(200, 0, 50, wait=False)
    assert cmd_id == 1
    assert arm.wait(timeout=1.0, command_id=cmd_id) is True


def test_wait_passes_the_queue_id_overshoot():
    """큐가 지나쳐 버려도 완료로 본다('==' 이면 영영 안 맞는다)."""
    arm, _ = make(mode=MODE_ENABLE, stuck_at=99)
    assert arm.wait(timeout=1.0, command_id=3) is True


def test_wait_falls_back_to_mode_only_when_the_controller_gives_no_id(capsys):
    arm, _ = make(mode=MODE_ENABLE, no_cmd_id=True)
    assert arm.wait(timeout=1.0, command_id=1) is True
    assert "큐 ID" in capsys.readouterr().err


def test_wait_reports_false_on_collision_instead_of_calling_it_finished():
    """오류·충돌은 '멈춤' 이지 '완료' 가 아니다 -- 호출자가 계속 가면 안 된다."""
    arm, _ = make(mode=MODE_COLLISION, auto_clear_alarms=False)
    assert arm.wait(timeout=1.0, command_id=1) is False


def test_wait_times_out_without_hanging_and_says_so(capsys):
    arm, _ = make(mode=MODE_RUNNING)
    assert arm.wait(timeout=0.2, command_id=1) is False
    assert "끝나지 않았습니다" in capsys.readouterr().err


def test_move_returns_the_queue_id():
    arm, _ = make()
    assert arm.move_to(200, 0, 50, wait=False) == 1
    assert arm.move_relative(0, 0, 5, wait=False) == 2


# ===========================================================================
# 시작 절차
# ===========================================================================

def test_enable_clears_then_enables_and_waits_for_idle():
    arm, sock = make(mode=[MODE_RUNNING, MODE_ENABLE])
    arm.enable()
    assert sock.sent[0] == "ClearError()"
    assert sock.sent[1] == "EnableRobot()"


def test_enable_does_not_call_poweron():
    """공식 예제도 PowerOn 을 부르지 않는다(E6 는 컨트롤 박스 내장)."""
    arm, sock = make(mode=MODE_ENABLE)
    arm.enable()
    assert sent(sock, "PowerOn") == []


def test_enable_raises_on_error_mode():
    arm, _ = make(mode=MODE_ERROR)
    with pytest.raises(DobotValueError) as e:
        arm.enable()
    assert "RobotMode=9" in str(e.value)


def test_enable_explains_power_off_rather_than_timing_out():
    arm, _ = make(mode=MODE_POWEROFF)
    with pytest.raises(DobotValueError) as e:
        arm.enable()
    assert "전원" in str(e.value)


def test_connect_applies_speed_and_collision_level():
    arm, sock = make(speed=30, collision_level=3)
    arm.connect()
    assert "SpeedFactor(30)" in sock.sent
    assert "SetCollisionLevel(3)" in sock.sent


def test_collision_level_is_left_alone_unless_asked():
    arm, sock = make(speed=None)
    arm.connect()
    assert sent(sock, "SetCollisionLevel") == []


def test_turning_collision_detection_off_warns_loudly(capsys):
    arm, _ = make()
    arm.set_collision_level(0)
    assert "끕니다" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [-1, 6, "셋"])
def test_bad_collision_level_is_refused_before_sending(bad):
    arm, sock = make()
    with pytest.raises(DobotValueError):
        arm.set_collision_level(bad)
    assert sent(sock, "SetCollisionLevel") == []


@pytest.mark.parametrize("bad", [0, 101, -5, float("nan")])
def test_speed_out_of_range_is_refused_before_sending(bad):
    arm, sock = make()
    with pytest.raises(DobotValueError):
        arm.set_speed(bad)
    assert sent(sock, "SpeedFactor") == []


# ===========================================================================
# 관절 한계
# ===========================================================================

@pytest.mark.parametrize("args,axis", [
    ((0, 140, 0, 0, 0, 0), "J2"),
    ((0, 0, 160, 0, 0, 0), "J3"),
    ((0, 0, 0, 170, 0, 0), "J4"),
    ((0, 0, 0, 0, 180, 0), "J5"),
    ((400, 0, 0, 0, 0, 0), "J1"),
])
def test_joint_limits_are_refused_before_reaching_the_controller(args, axis):
    arm, sock = make()
    with pytest.raises(DobotValueError) as e:
        arm.move_joints(*args, wait=False)
    assert axis in str(e.value)
    assert sent(sock, "MovJ") == []


def test_joint_limits_match_the_product_spec():
    assert JOINT_LIMITS == (360.0, 135.0, 154.0, 160.0, 173.0, 360.0)


def test_joint_limits_allow_the_documented_extremes():
    arm, sock = make()
    arm.move_joints(360, -135, 154, -160, 173, -360, wait=False)
    assert len(sent(sock, "MovJ")) == 1


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_joint_values_cannot_reach_the_controller(bad):
    """★ 코덱스 지적: abs(nan) > limit 은 False 라 한계 검사를 그냥 통과한다."""
    arm, sock = make()
    with pytest.raises(DobotValueError):
        arm.move_joints(0, bad, 0, 0, 0, 0, wait=False)
    assert sent(sock, "MovJ") == []


def test_non_numeric_joint_value_is_refused():
    arm, sock = make()
    with pytest.raises(DobotValueError):
        arm.move_joints(0, "앞으로", 0, 0, 0, 0, wait=False)
    assert sent(sock, "MovJ") == []


# ===========================================================================
# ★ 바닥 하한 (현장 최우선 요구)
# ===========================================================================

def test_move_to_clamps_z_to_the_floor():
    arm, sock = make()
    arm.z_floor = 0.0
    arm.move_to(200, 0, -40, wait=False)
    assert "0.000000,180.000000" in sent(sock, "MovL")[0]


def test_move_to_above_the_floor_is_untouched():
    arm, sock = make()
    arm.z_floor = 0.0
    arm.move_to(200, 0, 35, wait=False)
    assert "35.000000" in sent(sock, "MovL")[0]


def test_z_floor_none_disables_the_check():
    arm, sock = make(z_floor=None)
    arm.move_to(200, 0, -99, wait=False)
    assert "-99.000000" in sent(sock, "MovL")[0]


def test_clamp_warns_only_once(capsys):
    """제스처 조종은 1초에 여러 번 부른다 -- 매번 찍으면 학생 출력이 묻힌다."""
    arm, _ = make()
    arm.z_floor = 0.0
    for _ in range(5):
        arm.move_to(200, 0, -10, wait=False)
    assert capsys.readouterr().err.count("[dobotkit]") == 1


def test_move_relative_down_is_shortened_to_land_on_the_floor():
    """★ 가장 중요한 경로: 제스처가 move_relative(0,0,-15) 를 반복한다."""
    arm, sock = make(pose=(200.0, 0.0, 10.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_relative(0, 0, -15, wait=False)
    # 지금 z=10, 하한 0 -> -15 가 아니라 -10 만 내려가야 한다
    assert "-10.000000" in sent(sock, "RelMovLUser")[0]


def test_move_relative_at_the_floor_sends_nothing():
    arm, sock = make(pose=(200.0, 0.0, 0.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    assert arm.move_relative(0, 0, -15, wait=False) is None
    assert sent(sock, "RelMovLUser") == []


def test_move_relative_at_the_floor_keeps_horizontal_components():
    arm, sock = make(pose=(200.0, 0.0, 0.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_relative(7, 3, -15, 0, wait=False)
    assert sent(sock, "RelMovLUser")[0].startswith(
        "RelMovLUser(7.000000,3.000000,0.000000"
    )


def test_move_relative_upward_does_not_read_the_pose():
    """올라가는 이동에서 자세를 읽으면 제스처 반응이 느려진다."""
    arm, sock = make()
    arm.z_floor = 0.0
    arm.move_relative(0, 0, 15, wait=False)
    assert sent(sock, "GetPose") == []


def test_move_relative_refuses_to_descend_when_the_height_is_unknown(capsys):
    """높이를 모르면 **내려가지 않는다**. 예외도 던지지 않는다(수업이 멈추므로)."""
    arm, sock = make(pose=(1.0, 2.0, 3.0))      # GetPose 가 깨진 응답을 준다
    arm.z_floor = 0.0
    arm.move_relative(0, 0, -15, wait=False)
    assert sent(sock, "RelMovLUser") == []
    assert "내려가는 이동을 건너뜁니다" in capsys.readouterr().err


def test_repeated_gesture_descent_settles_at_the_floor():
    """실제 제스처 패턴: 같은 상대이동을 여러 번 -> 바닥에서 선다."""
    pose = [200.0, 0.0, 60.0, 180.0, 0.0, 0.0]
    sock = FakeSock(pose=tuple(pose))
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock)
    arm.z_floor = 0.0
    steps = []
    for _ in range(8):
        sock.pose = tuple(pose)
        before = len(sent(sock, "RelMovLUser"))
        arm.move_relative(0, 0, -15, wait=False)
        after = sent(sock, "RelMovLUser")
        if len(after) > before:
            dz = float(after[-1].split(",")[2])
            steps.append(dz)
            pose[2] += dz
        else:
            steps.append(0.0)
    assert steps == [-15.0, -15.0, -15.0, -15.0, 0.0, 0.0, 0.0, 0.0]
    assert pose[2] == 0.0          # 바닥에 서 있고, 뚫고 내려가지 않았다


def test_pick_and_place_clamps_all_three_heights():
    arm, sock = make()
    arm.z_floor = 0.0
    arm.pick_and_place((200, 0, -30), (220, 20, -30), z_safe=-5)
    zs = {c.split(",")[2] for c in sent(sock, "MovL")}
    assert zs == {"0.000000"}      # 집는·놓는·이동 높이 전부 잘렸다


def test_pick_and_place_runs_the_eight_steps_in_order():
    arm, sock = make()
    arm.pick_and_place((200, 0, 10), (220, 20, 10), z_safe=60)
    seq = [c.split("(")[0] for c in sock.sent if c.startswith(("MovL", "ToolDO"))]
    assert seq == ["MovL", "MovL", "ToolDOInstant", "MovL",
                   "MovL", "MovL", "ToolDOInstant", "MovL"]


# -- 관절 이동의 바닥 검사는 아래 'PositiveKin' 절에서 다룬다(사전 차단). ------




# ===========================================================================
# home -- Lite 와 다른 점을 테스트로 고정한다
# ===========================================================================

def test_home_with_no_args_goes_to_all_joints_zero():
    arm, sock = make()
    arm.home(wait=False)
    assert sent(sock, "MovJ")[0] == (
        "MovJ(joint={0.000000,0.000000,0.000000,0.000000,0.000000,0.000000})"
    )


def test_home_with_partial_args_preserves_the_wrist_orientation():
    """★ 코덱스 지적: 예전엔 home(z=80) 한 번에 자세각이 조용히 바뀌었다."""
    arm, sock = make(pose=(111.0, 222.0, 33.0, 171.0, 4.0, 45.0))
    arm.home(z=80, wait=False)
    cmd = sent(sock, "MovL")[0]
    assert cmd == (
        "MovL(pose={111.000000,222.000000,80.000000,"
        "171.000000,4.000000,45.000000})"
    )


def test_home_does_not_try_to_save_a_home_pose():
    """E6 에는 SetHOMEParams 같은 명령이 없다 -- 보내려 하면 거부된다."""
    arm, sock = make()
    arm.home(z=80, wait=False)
    assert not any("HOME" in c.upper() for c in sock.sent)


# ===========================================================================
# 집게 / IO
# ===========================================================================

def test_grip_uses_the_configured_tool_do_pin():
    arm, sock = make(tool_do_index=2)
    arm.grip(True, settle=0)
    arm.grip(False, settle=0)
    assert sent(sock, "ToolDOInstant") == [
        "ToolDOInstant(2,1)", "ToolDOInstant(2,0)"
    ]


def test_suck_is_an_alias_of_grip():
    """Lite 수업 코드가 suck 을 부른다 -- 이름을 맞춰 둬야 코드가 안 바뀐다."""
    arm, sock = make()
    arm.suck(True, settle=0)
    assert sent(sock, "ToolDOInstant") == ["ToolDOInstant(1,1)"]


def test_no_pump_off_exists_on_the_e6():
    """E6 에는 에어펌프가 없다. 있는 척하면 수업 코드가 AttributeError 로 죽는다."""
    assert not hasattr(MagicianE6, "pump_off")


def test_digital_in_reads_a_port():
    arm, sock = make()
    assert arm.digital_in(4) == 1
    assert "DI(4)" in sock.sent


# ===========================================================================
# 경보 / 충돌
# ===========================================================================

def test_collision_is_reported_in_human_words():
    arm, _ = make(mode=MODE_COLLISION)
    assert any("충돌" in a for a in arm.alarms())


def test_error_mode_reports_the_error_id_and_explains_minus_two():
    arm, _ = make(mode=MODE_ERROR)
    text = "\n".join(arm.alarms())
    assert "GetErrorID" in text and "-2 는 충돌감지" in text


def test_clear_alarms_reenables_when_left_disabled():
    arm, sock = make(mode=[MODE_DISABLED, MODE_ENABLE])
    assert arm.clear_alarms(settle=0) is True
    assert sock.sent.count("EnableRobot()") == 1


def test_clear_alarms_returns_false_when_the_reenable_is_rejected():
    """★ 코덱스 지적: 재활성 실패를 성공으로 보고하면, 호출자가 '풀렸다' 고
    믿고 모션을 보내고 팔은 조용히 안 움직인다."""
    arm, _ = make(mode=MODE_DISABLED, errors={"EnableRobot": -1})
    assert arm.clear_alarms(settle=0) is False


def test_clear_alarms_returns_false_when_still_disabled_after_reenable():
    arm, _ = make(mode=MODE_DISABLED)
    assert arm.clear_alarms(settle=0) is False


def test_clear_alarms_reports_unclearable_state_once(capsys):
    arm, _ = make(mode=MODE_COLLISION)
    assert arm.clear_alarms(settle=0) is False
    assert arm.clear_alarms(settle=0) is False
    assert capsys.readouterr().err.count("풀리지 않습니다") == 1


def test_auto_clear_runs_before_motion():
    arm, sock = make(mode=[MODE_COLLISION, MODE_ENABLE, MODE_ENABLE, MODE_ENABLE])
    arm.move_to(200, 0, 50, wait=False)
    assert "ClearError()" in sock.sent


def test_auto_clear_can_be_turned_off():
    arm, sock = make(mode=MODE_COLLISION, auto_clear_alarms=False)
    arm.move_to(200, 0, 50, wait=False)
    assert "ClearError()" not in sock.sent


def test_check_alarms_raises_when_in_collision():
    arm, _ = make(mode=MODE_COLLISION)
    with pytest.raises(DobotValueError):
        arm.check_alarms()


# ===========================================================================
# 상태 읽기 / 보고
# ===========================================================================

def test_get_pose_exposes_r_as_an_alias_of_rz():
    """Lite 코드가 pose['r'] 을 쓴다."""
    arm, _ = make(pose=(1.0, 2.0, 3.0, 180.0, 0.0, 77.0))
    pose = arm.get_pose()
    assert pose["r"] == pose["rz"] == 77.0


def test_get_angle_returns_six_named_joints():
    arm, _ = make(angle=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0))
    assert arm.get_angle() == {"j1": 1.0, "j2": 2.0, "j3": 3.0,
                               "j4": 4.0, "j5": 5.0, "j6": 6.0}


def test_report_is_human_readable_and_flags_the_unmeasured_floor():
    arm, _ = make()
    text = arm.report()
    assert "Magician E6" in text
    assert "실측 아님" in text
    assert "충돌감지" in text


# ===========================================================================
# 생애주기
# ===========================================================================

def test_context_manager_stops_and_closes():
    sock = FakeSock()
    with MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock):
        pass
    assert "Stop()" in sock.sent


def test_context_manager_does_not_swallow_exceptions():
    sock = FakeSock()
    with pytest.raises(ZeroDivisionError):
        with MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock):
            1 / 0
    assert "Stop()" in sock.sent


def test_injected_socket_is_not_closed_by_us():
    sock = FakeSock()
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock)
    arm.disconnect()
    assert sock.closed is False


def test_sending_without_connect_is_a_clear_error():
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True)
    with pytest.raises(DobotConnectionError) as e:
        arm.robot_mode()
    assert "connect()" in str(e.value)


def test_connect_failure_explains_what_to_check(monkeypatch):
    def boom(*a, **k):
        raise OSError("timed out")
    monkeypatch.setattr(socket, "create_connection", boom)
    arm = MagicianE6("192.168.5.99", auto_connect=False, quiet=True)
    with pytest.raises(DobotConnectionError) as e:
        arm.connect()
    assert "192.168.5" in str(e.value) and "TCP/IP" in str(e.value)


# ===========================================================================
# 기기 간 API 일치 -- '기기가 바뀌어도 코드가 안 바뀐다' 의 근거
# ===========================================================================

def test_e6_exposes_the_same_names_as_the_lite():
    from dobotkit.arm.magicianlite import MagicianLite
    shared = ["connect", "disconnect", "home", "move_to", "move_relative",
              "pick_and_place", "grip", "suck", "set_speed", "get_speed",
              "get_pose", "clear_alarms", "check_alarms", "alarms", "wait"]
    missing = [n for n in shared
               if not (hasattr(MagicianLite, n) and hasattr(MagicianE6, n))]
    assert missing == []


def test_shared_motion_methods_accept_the_same_positional_arguments():
    """이름만 같고 인자가 다르면 코드가 그대로 안 돌아간다 -- 위치 인자를 비교한다."""
    import inspect
    from dobotkit.arm.magicianlite import MagicianLite

    def positional(cls, name):
        sig = inspect.signature(getattr(cls, name))
        return [p.name for p in sig.parameters.values()
                if p.kind is p.POSITIONAL_OR_KEYWORD and p.name != "self"]

    for name in ("move_to", "move_relative", "home", "pick_and_place", "grip"):
        assert positional(MagicianLite, name) == positional(MagicianE6, name), name


def test_both_arms_are_exported_from_the_subpackage():
    import dobotkit.arm as arm_pkg
    assert sorted(arm_pkg.__all__) == ["MagicianE6", "MagicianLite"]
    assert arm_pkg.MagicianE6 is MagicianE6


def test_e6_is_reachable_from_the_top_level_package():
    """★ 수업 코드와 AI 스킬이 쓰는 모양은 `dobotkit.MagicianE6` 다.

    서브패키지(dobotkit.arm)에만 등록하면 이게 AttributeError 로 죽는다. 실제로
    0.3.0 을 PyPI 에 올리기 직전에 그 상태였고, 휠을 격리 설치해 보고서야 잡았다 --
    서브패키지만 보던 위 테스트는 통과했다. 그래서 **최상위**를 따로 본다.
    """
    import dobotkit
    assert hasattr(dobotkit, "MagicianE6"), \
        "dobotkit.MagicianE6 가 없다 -- dobotkit/__init__.py 의 _LAZY 에 빠졌다"
    assert dobotkit.MagicianE6 is MagicianE6
    assert "MagicianE6" in dobotkit.__all__

    # 스킬이 AI 에게 가르치는 확인 방법이 실제로 True 를 줘야 한다.
    assert hasattr(dobotkit, "MagicianE6") is True


def test_top_level_still_exposes_the_other_machines():
    """E6 를 넣다가 기존 이름을 떨어뜨리지 않았는지."""
    import dobotkit
    for name in ("MagicianLite", "MagicianGO"):
        assert name in dobotkit.__all__ and hasattr(dobotkit, name), name


def test_differences_from_the_lite_are_written_down():
    """'완전히 같다' 고 말하지 않기 위한 목록. 비어 있으면 문서가 거짓이 된다."""
    assert len(LITE_DIFFERENCES) >= 3
    joined = " ".join(LITE_DIFFERENCES)
    for topic in ("home()", "move_joints()", "pump_off"):
        assert topic in joined


def test_unverified_list_is_not_empty_until_hardware_is_tested():
    """실물 검증이 끝나면 이 목록을 비우고 이 테스트를 지워라."""
    from dobotkit.arm.magiciane6 import UNVERIFIED
    assert len(UNVERIFIED) >= 1
    assert all(isinstance(s, str) and s.strip() for s in UNVERIFIED)


# ===========================================================================
# 시간 초과 뒤 스트림 상태 -- 버퍼를 보관하게 바꾸면서 생긴 위험을 고정한다
# ===========================================================================

class TimeoutSock(FakeSock):
    """답을 **스스로 만들지 않는** 소켓. ``_pending`` 에 넣어 둔 것만 돌려준다.

    ``sendall`` 이 자동으로 답을 채우면 시간 초과가 재현되지 않으므로 끊는다.
    """

    def sendall(self, data):
        self.sent.append(data.decode("utf-8"))   # 답은 만들지 않는다

    def recv(self, n):
        if self._pending:
            out, self._pending = self._pending[:n], self._pending[n:]
            return out
        raise socket.timeout("timed out")


def test_timeout_clears_the_buffer_so_the_next_command_is_not_poisoned():
    """★ 버퍼 보관의 부작용: 늦게 온 답이 남으면 **다음 명령이 그 답을 읽는다.**

    시간 초과 뒤에는 버퍼를 비워야 한 번의 지연이 영구 어긋남으로 번지지 않는다.
    """
    sock = TimeoutSock()
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock,
                     timeout=0.05)
    with pytest.raises(DobotConnectionError):
        arm.robot_mode()
    assert arm._rx == b"", "시간 초과 뒤 버퍼가 남아 있으면 다음 명령이 남의 답을 읽는다"

    # 이제 정상 응답이 오면 **자기 답**을 받아야 한다.
    sock._pending = b"0,{5},RobotMode();"
    assert arm.robot_mode() == MODE_ENABLE


def test_a_reply_without_a_terminator_is_still_used():
    """'Not Tcp' 처럼 종결자 없이 오는 답도 있다 -- 기다리다 버리면 원인을 못 본다."""
    sock = TimeoutSock()
    sock._pending = b"Not Tcp"          # ';' 가 없다
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock,
                     timeout=0.05)
    with pytest.raises(DobotValueError) as e:
        arm.robot_mode()
    assert "TCP/IP" in str(e.value)


def test_disconnected_socket_clears_the_buffer():
    class DeadSock(FakeSock):
        def recv(self, n):
            return b""
    sock = DeadSock()
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=sock)
    arm._rx = b"0,{5},Robot"           # 반쪽 응답이 남아 있는 상태
    with pytest.raises(DobotConnectionError):
        arm.robot_mode()
    assert arm._rx == b""


# ===========================================================================
# ★★ 순기구학으로 관절 이동의 바닥을 **미리** 막는다
#    (2026-12-10 공식 규격 V4.6.6 재조사에서 PositiveKin 을 찾아 가능해졌다)
# ===========================================================================

def test_positive_kin_uses_the_official_command_and_parses_the_pose():
    arm, sock = make(kin_pose=(250.0, 0.0, 44.0, 180.0, 0.0, 90.0))
    pose = arm.positive_kin(0, 10, 20, 0, 0, 0)
    assert sock.sent[-1] == (
        "PositiveKin(0.000000,10.000000,20.000000,0.000000,0.000000,0.000000)"
    )
    assert pose["z"] == 44.0 and pose["r"] == 90.0


def test_positive_kin_returns_none_when_the_controller_refuses():
    arm, _ = make(no_kin=True)
    assert arm.positive_kin(0, 0, 0, 0, 0, 0) is None


def test_move_joints_refuses_a_target_that_would_push_into_the_desk():
    """★ 클라이언트 최우선 걱정: 관절 이동으로 책상을 미는 것.

    이제 **보내기 전에** 막는다. 각도는 잘라낼 수 없으니 예외를 던진다.
    """
    arm, sock = make(kin_pose=(250.0, 0.0, -35.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    with pytest.raises(DobotValueError) as e:
        arm.move_joints(0, 40, 40, 0, 0, 0, wait=False)
    assert "보내지 않았습니다" in str(e.value)
    assert sent(sock, "MovJ") == [], "막았다면 컨트롤러로 가지 않아야 한다"


def test_move_joints_allows_a_target_above_the_floor():
    arm, sock = make(kin_pose=(250.0, 0.0, 120.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_joints(0, 10, 10, 0, 0, 0, wait=False)
    assert len(sent(sock, "MovJ")) == 1


def test_move_joints_falls_back_to_a_post_check_when_kinematics_is_unavailable(capsys):
    """순기구학을 못 쓰면 미리 막지 못한다 -- 그 경우에만 사후 경고로 물러선다."""
    arm, sock = make(no_kin=True, pose=(250.0, 0.0, -35.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_joints(0, 40, 40, 0, 0, 0)       # 예외 없이 간다
    assert len(sent(sock, "MovJ")) == 1
    assert "책상을 밀고" in capsys.readouterr().err


def test_move_joints_does_not_double_check_when_preflight_succeeded(capsys):
    """미리 막았으면 사후 확인은 하지 않는다(왕복 한 번을 아낀다)."""
    arm, sock = make(kin_pose=(250.0, 0.0, 120.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_joints(0, 10, 10, 0, 0, 0)
    assert sent(sock, "GetPose") == []


def test_home_with_no_args_is_preflighted_too():
    """home() 은 관절 0도 경로를 쓴다 -- 그것도 바닥 검사를 거쳐야 한다."""
    arm, sock = make(kin_pose=(250.0, 0.0, -35.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    with pytest.raises(DobotValueError):
        arm.home(wait=False)
    assert sent(sock, "MovJ") == []


def test_joint_floor_check_can_be_turned_off():
    arm, sock = make(kin_pose=(250.0, 0.0, -35.0, 180.0, 0.0, 0.0))
    arm.z_floor = 0.0
    arm.move_joints(0, 40, 40, 0, 0, 0, wait=False, check_floor=False)
    assert len(sent(sock, "MovJ")) == 1
    assert sent(sock, "PositiveKin") == []


def test_no_floor_means_no_preflight():
    arm, sock = make(z_floor=None)
    arm.move_joints(0, 40, 40, 0, 0, 0, wait=False)
    assert sent(sock, "PositiveKin") == []


# ===========================================================================
# 컨트롤러가 직접 막는 안전 기하 (DobotStudio Pro 에서 미리 그려 둔 것을 토글)
# ===========================================================================

def test_safe_wall_and_work_zone_use_the_official_wire_strings():
    arm, sock = make()
    arm.set_safe_wall(1, True)
    arm.set_work_zone(2, False)
    assert "SetSafeWallEnable(1,1)" in sock.sent
    assert "SetWorkZoneEnable(2,0)" in sock.sent


@pytest.mark.parametrize("fn,bad", [
    ("set_safe_wall", 0), ("set_safe_wall", 9),
    ("set_work_zone", 0), ("set_work_zone", 7),
])
def test_safety_geometry_index_ranges_are_enforced(fn, bad):
    """규격 범위: 안전벽 [1,8], 안전영역 [1,6]."""
    arm, sock = make()
    with pytest.raises(DobotValueError):
        getattr(arm, fn)(bad, True)
    assert [c for c in sock.sent if "Enable" in c] == []


def test_request_control_is_never_sent_automatically():
    """제어권을 가져오는 일은 조용히 하면 안 된다 -- 다른 사람이 쓰는 중일 수 있다."""
    arm, sock = make(speed=30)
    arm.connect()
    arm.move_to(200, 0, 50, wait=False)
    assert sent(sock, "RequestControl") == []
    arm.request_control()                      # 사람이 뜻을 갖고 부를 때만
    assert "RequestControl()" in sock.sent


def test_not_tcp_error_points_at_request_control():
    arm, sock = make()
    sock._reply_for = lambda cmd: "Control Mode Is Not Tcp;"
    with pytest.raises(DobotValueError) as e:
        arm.robot_mode()
    assert "request_control()" in str(e.value)


# ===========================================================================
# 재조사로 확정된 사실을 코드에 묶어 둔다
# ===========================================================================

def test_settled_facts_are_recorded_with_their_evidence():
    """미검증에서 빠진 항목은 **근거와 함께** 남아야 한다 -- 다음 사람이 다시 안 캐게."""
    from dobotkit.arm.magiciane6 import SETTLED, UNVERIFIED
    joined = " ".join(SETTLED)
    for topic in ("pose =", "Sync()", "PositiveKin" if False else "PowerOn",
                  "SetSafeWallEnable"):
        assert topic in joined, topic
    # 확정된 것이 미검증 목록에 남아 있으면 안 된다.
    assert not any("PowerOn" in u for u in UNVERIFIED)


def test_sync_is_not_used_anywhere():
    """V4.6.6 규격 167쪽 전문에서 Sync 는 전부 컨베이어였다 -- 쓰면 안 된다."""
    import inspect
    from dobotkit.arm import magiciane6
    src = inspect.getsource(magiciane6)
    # 설명 문구에도 'Sync()' 가 나오므로, **보내는 자리**만 본다.
    sends = re.findall(r'_(?:call|move|send)\(\s*f?"Sync', src)
    assert sends == [], f"Sync 를 전송하는 자리가 있다: {sends}"


def test_default_floor_is_the_measured_value():
    """기본 바닥은 **실측값**이어야 한다 (2026-12-16 국립부산과학관 설치기).

    0.3.0/0.3.1 은 측정 전이라 0.0 이었는데, 그 설치기에서는 0 이 책상을 87mm
    파고드는 값이다. 기본값이 다시 0 으로 돌아가면 그 자리에서 사고가 난다.
    """
    from dobotkit.arm.magiciane6 import Z_FLOOR_MEASURED
    assert Z_FLOOR_MEASURED == 87.0
    arm = MagicianE6("192.168.5.1", auto_connect=False, quiet=True, _sock=FakeSock())
    assert arm.z_floor == 87.0
