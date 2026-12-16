"""High-level Magician Lite arm over DobotLink.

:class:`MagicianLite` is the ergonomic, intent-revealing front door to the
DobotLink-mediated Magician Lite arm. It wraps a
:class:`~dobotkit.arm.commands.ArmCommands` (which speaks the DobotLink
JSON-RPC surface through a :class:`~dobotkit.link.DobotLinkClient`) and
exposes the everyday operations directly -- connect, home, move,
pick-and-place -- plus the effector/sensor/IO
:mod:`~dobotkit.arm.groups` facades.

Design highlights
------------------
* **기본으로 기다린다 (0.2.3~).** ``move_to``/``move_relative``/``suck``/``grip``/``servo``
  는 그 줄에서 동작이 끝난 뒤 반환한다 — 블록 순서 = 실행 순서. 이동은
  ``isWaitForFinish=true`` + ``timeout`` 으로 DobotLink 가 막고, 흡착·집게는 큐가 빈 뒤
  ``settle`` 초 머문다. ``wait=False`` 면 예전처럼 큐에만 넣고 바로 반환(연속 경로용).
  ``set_speed``/``disconnect``/``pump_off(wait=False)`` 는 즉시 — 정지가 바로 먹어야 한다.
* **Safe teardown.** Used as a context manager, ``__exit__`` always stops
  the queue and disconnects -- even if the ``with`` body raised -- and
  never suppresses the original exception.
* **``port="auto"``.** Resolves to the first port DobotLink's
  ``SearchDobot`` reports, at :meth:`connect` time.
"""
from __future__ import annotations

import sys
import time
import warnings
from typing import Any, List, Optional, Tuple

from dobotkit.arm.alarms import Alarm, decode_alarms
from dobotkit.arm.commands import ArmCommands
from dobotkit.arm.groups import EffectorGroup, IOGroup, SensorGroup
from dobotkit.enums import PTPMode
from dobotkit.exceptions import DobotAlarmError, DobotConnectionError, DobotValueError

__all__ = ["MagicianLite"]

# 흡착·집게를 켜고/끈 뒤 큐 안에서 머무는 시간(초). 공기 압력이 차고 빠질 시간.
# pick_and_place 의 settle_ms=200 보다 넉넉히 — 학생 코드는 잡자마자 바로 든다.
EFFECTOR_SETTLE = 0.5

# -- 좌표계 통일 (2026-12-07 DT1524100322 실측) ------------------------------
# Lite 의 직교좌표계 전체는 컨트롤러에 저장된 '공구 길이' 하나에 끌려다닌다.
# 그런데 GetEndEffectorParams 는 어떤 상태에서든 {0,0,0} 을 돌려주므로 **읽어서
# 확인할 수 없다**. 고정 자세에서 GetHOMEParams.x 로 측정한 값:
#     공구 길이 없음                 107.000
#     SetEndEffectorType(1|2)        200.000   (+93.00mm)  <- 표준으로 삼는다
#     SetEndEffectorType(3|4|5)      185.540   (+78.54mm)
#     SetEndEffectorType(0)          아무것도 안 함(현재 값 유지, 복구 안 됨)
#     SetEndEffectorParams(0,0,0)    93mm 가 사라진다(전원 재투입하면 복구)
# EndEffectorType 은 비휘발성이라 부팅 때 그 길이가 다시 적재된다 → 흡착·집게로
# 저장된 기기와 레이저로 저장된 기기는 영구히 14.46mm 어긋난다. 그래서
# '읽어서 비교'가 아니라 **연결할 때마다 단언**하는 것만이 통일 수단이다.
#
# ★ 1(흡착)과 2(집게)는 **공구 길이가 똑같다**(둘 다 93.00mm). 2026-12-08 집게가
# 달린 2호기에서 1↔2 를 왕복시키며 확인: GetHOMEParams.x 가 **+0.0000** 으로
# 꿈쩍도 하지 않는다. 그래서 좌표계를 맞추려고 집게 기기에 흡착(1)이라고 적을
# 이유가 없다 — 길이가 맞는 둘 중 **어느 쪽이든 그대로 둔다**. 길이가 틀린
# 0·3·4·5 일 때만 고친다(그때 쓸 기본값이 DEFAULT_EFFECTOR_TYPE).
# 부산과학관 수업은 펜·레이저를 아예 쓰지 않는다(사용자 확인 2026-12-08)
# — 그래서 93mm 로 맞추는 것이 늘 옳다.
FRAME_EFFECTOR_TYPES: Tuple[int, ...] = (1, 2)   # SUCTION_CUP, GRIPPER → 93.00mm
DEFAULT_EFFECTOR_TYPE = 1                        # 길이가 틀린 기기를 고칠 때 쓰는 값

# ⚠️ 이건 **컨트롤러가 믿는** 공구 길이일 뿐, 실제로 달린 공구의 길이가 아니다.
# 1호기는 흡착컵, 2호기는 집게인데 컨트롤러는 둘 다 93.00mm 로 계산한다. 즉
# 좌표계를 통일해도 **물리적인 끝점은 공구가 다른 만큼 어긋난다.** 이건 소프트
# 웨어로 알 수 없고(어떤 공구가 달렸는지 읽을 방법이 없다) 자로 재야 한다.
FRAME_EFFECTOR_TYPE = DEFAULT_EFFECTOR_TYPE      # 하위 호환(0.2.4 에서 쓰던 이름)

# -- 직각 홈값은 **기기마다 다르다** (2026-12-08 2호기에서 발견) --------------
# HOMEParams 는 '관절 구성'이 아니라 **직교 자세**다. 그래서 "모든 관절 0°" 를
# 홈으로 쓰려면 그 자세의 직교 좌표를 알아야 하는데, 그 좌표가 기기별로 다르다.
# 펌웨어가 같아도(둘 다 2.0.8) 컨트롤러에 저장된 링크 길이가 다르기 때문이다.
# 고정 공구 길이 93.00mm 에서 r = X0 + L1·sin(J2) + L2·cos(J3) 를 적합한 결과
# (두 기기 모두 RMS 0.0000mm — 이게 컨트롤러의 내부 모델이다):
#
#     기기            X0       L1        L2        관절 0° 자세 (x, z)
#     DT1524100322  93.000   150.289   146.216    239.2156, 149.3978
#     DT1524100561  92.9999  150.6574  147.7704   240.7702, 150.5386
#
# → L2 가 1.55mm 다르고, 그만큼 직각 홈의 x 도 다르다. **한 기기에서 읽은 값을
# 다른 기기에 적어 넣으면 그 기기의 관절은 직각이 아니다.** 그래서 직각 홈은
# 상수로 박지 않고 :meth:`set_right_angle_home` 으로 기기마다 측정해서 쓴다.
#
# 아래 두 띠는 "직각 홈이 적혀 있는가" 를 **움직이지 않고** 판정하기 위한 것이다
# (공장 기본값은 x=200.0 / z=0.0 이라 멀찍이 구분된다). 기기가 늘어 이 띠를
# 벗어나면 띠를 넓히지 말고 위 표에 기기를 추가하고 근거를 함께 적어라.
HOME_RIGHT_ANGLE_X_BAND: Tuple[float, float] = (235.0, 245.0)
HOME_RIGHT_ANGLE_Z_BAND: Tuple[float, float] = (145.0, 155.0)

# -- 바닥 하한 (2026-12-08 현장 최우선 요구) ---------------------------------
# 증상: z 를 과하게 내리면 팔이 책상을 밀고, 그 반작용으로 **본체가 들린다**(고장 우려).
#
# 왜 소프트웨어로 막을 수 있는가 — 베이스가 **바로 그 책상에 앉아 있다**. 그래서
# 책상면은 로봇 좌표계에서 **고정된 높이**이고, 기기마다 달라지지 않는다(저장된 링크
# 상수 차이로 1.5mm 급만 흔들린다). 검증된 M1 픽앤플레이스가 **z = 0 에서 집는다**
# — 즉 z=0 이 작업면이고, 그보다 아래는 책상을 누르는 것이다.
#
# 컨트롤러에는 이 한계를 넣을 자리가 없다(`SetSafeApproachParams` 는 code 170 부재,
# 작업공간 경보 34 는 관절 한계일 뿐 책상면을 모른다). 그래서 라이브러리가 막는다.
#
# ★ 예외를 던지지 않고 **잘라낸다(clamp)**. 가장 위험한 쓰임이 제스처 조종
# (`move_relative(0, 0, -15)` 를 손짓마다 반복 — M2 텔레오퍼레이션)인데, 거기서
# 예외를 던지면 수업이 멈춘다. 잘라내면 팔은 바닥에서 서고 학생은 경고를 본다.
# ★ 하한은 **공구마다 다르다** (2026-12-09 1호기 실측으로 확정).
# 컨트롤러는 흡착컵과 집게를 **둘 다 93.00mm** 로 계산하지만 실제 길이가 다르다.
# 그래서 '명령 z 가 얼마일 때 공구 끝이 책상에 닿는가' 가 공구마다 다르다:
#
#     공구            작업면(명령 z)   근거
#     집게 (type 2)        0          M1 픽앤플레이스 실측 2026-11-27 (매트 위)
#     흡착 (type 1)      -50          1호기 실측 2026-12-09, x=230 에서 ±1mm
#
# → **흡착컵은 컨트롤러가 믿는 93mm 보다 ~50mm 짧다.** 같은 좌표를 쳤을 때 두 기기의
#   끝점이 그만큼 어긋난다(어제 찾은 링크 상수 차이 1.5mm 와는 차원이 다르다).
#
# ⚠️ 두 값의 기준이 완전히 같지는 않다 — 집게 0 은 **매트 위**, 흡착 -50 은 **맨 책상**
# 이고 다른 날 다른 기기에서 쟀다. 한 기기에 두 공구를 번갈아 끼워 같은 자리에서 재는
# 것이 가장 깨끗하지만 현장 사정으로 못 했다. 매트를 깔면 그 두께만큼 올려라
# (`MagicianLite(z_floor=...)`).
#
# ★ 하한의 '모양' 은 **평면 하나**가 맞다. 팔이 닿을 수 있는 최저 z 는 x 에 따라 크게
# 달라지지만(x=150 에서 -3, x=200 에서 -30, x=230 에서 -55 쯤 — 앞으로 나올수록 깊다),
# 막아야 하는 **책상은 수평 평면**이다. x 가 작으면 팔이 책상에 닿지도 못하고, 앞으로
# 나올 때만 닿는데, 평면 하한이 그 경우를 정확히 덮는다.
# ★ 2026-12-16 현장 보고로 집게 값을 고쳤다 (0.0 -> -50.0).
#
# 무슨 일이 있었나: A2 틱택토가 블록을 못 집었다. 예제는 table_z=-47 로 내려가야 하는데
# 집게 바닥이 0 이라 **전부 0 으로 잘렸다.** h1_1대_집게_카메라자리(-17)도 같이 막혔다.
#
# 왜 틀렸나: 집게 0 은 **M1 리그(매트 위)에서 2026-11-27 에 잰 값 하나**였는데, 그것을
# 모든 집게에 일반화했다. 그런데 **같은 공구라도 리그가 다르면 작업면 높이가 다르다** --
# A2·H1 리그는 매트가 없어 -47·-17 이 정상 집는 높이다. 공구별로만 나눈 것이 설계 실수였다.
#
# 왜 -50 이 안전한가: 바닥의 진짜 목적은 **제스처 조종이 move_relative(0,0,-15) 를
# 반복해 -100, -200 까지 파고드는 것**을 막는 것이다. -50 에서도 그건 그대로 막힌다.
# M1 은 pick_z() 기본이 0 이라 애초에 음수를 보내지 않으므로 영향이 없다.
#
# ★ 근본 해결은 **리그마다 선언**하는 것이다: MagicianLite(z_floor=table_z).
#   아래 표는 '그 리그를 모를 때 쓰는 가장 깊은 안전값' 일 뿐이다.
Z_FLOOR_BY_TOOL = {
    1: -50.0,   # SUCTION_CUP
    2: -50.0,   # GRIPPER — 2026-12-16 에 0.0 에서 내렸다(위 설명)
}

# 공구 종류를 읽지 못했을 때 쓰는 값. **안전한 쪽(높은 쪽)으로** 둔다 — 틀렸을 때
# 집기가 안 되는 것이 팔이 책상을 미는 것보다 낫다.
Z_FLOOR_FALLBACK = 0.0

Z_FLOOR_DEFAULT = Z_FLOOR_FALLBACK   # 하위 호환(0.2.6 에서 쓰던 이름)

# `z_floor=` 를 아예 주지 않았다는 표시. None 은 '검사하지 마라' 라는 뜻이라 쓸 수 없다.
_Z_FLOOR_AUTO = "auto"

# 손실 스텝 감지 임계(도). 설정 범위 8~15, 작을수록 민감 → 최민감으로 고정.
# getter 가 없다(GetLostStepValue → code 170). 이것도 단언만 가능하다.
LOST_STEP_DEGREES = 8.0

# 공장 기본 절대 속도(전원 투입 직후 GetPTPCoordinateParams/GetPTPJointParams 실측값).
_XYZ_VEL, _XYZ_ACC, _R_VEL, _R_ACC = 300, 400, 200, 200
_JOINT_VEL = [300, 300, 300, 200]
_JOINT_ACC = [400, 400, 400, 200]

# A 3-component Cartesian waypoint (x, y, z).
Point = Tuple[float, float, float]


class MagicianLite:
    """Ergonomic high-level control of a Dobot Magician Lite arm via DobotLink."""

    def __init__(
        self,
        port: str = "auto",
        *,
        host: str = "localhost",
        ws_port: int = 9090,
        timeout: float = 10.0,
        auto_connect: bool = True,
        auto_clear_alarms: bool = True,
        normalize_frame: bool = True,
        z_floor: Any = _Z_FLOOR_AUTO,
        speed: Optional[float] = 50,
        _client: Optional[Any] = None,
    ) -> None:
        """Create a MagicianLite.

        Args:
            port: DobotLink port name (e.g. ``"COM3"``). The special value
                ``"auto"`` resolves to the first port reported by
                :meth:`~dobotkit.arm.commands.ArmCommands.search` when
                :meth:`connect` runs.
            host: DobotLink WebSocket host.
            ws_port: DobotLink WebSocket port.
            timeout: Seconds to wait for the DobotLink connection and each RPC
                response.
            auto_connect: When ``True`` (default), :meth:`connect` is called
                during construction.
            speed: 연결할 때 맞출 이동 속도(%, 1~100, 기본 50). 컨트롤러는 속도를
                전원이 꺼질 때까지 기억하므로, 이걸 안 하면 직전에 DobotLab·Robot 탭이
                남긴 속도로 움직인다. ``None`` 이면 컨트롤러 값을 그대로 둔다.
            normalize_frame: ``True``(기본)면 연결할 때 :meth:`apply_frame` 을 불러
                **좌표계를 전 기기 공통값으로 단언**한다 — 공구 길이 93.00mm,
                홈 = 모든 관절 0°(모든 축 직각), 손실 스텝 임계 8°. 이 세 값은
                읽어서 확인할 방법이 없고(``GetEndEffectorParams`` 는 언제나
                ``0,0,0``), 다른 소프트웨어가 바꿔 놓으면 같은 좌표가 최대 93mm
                어긋난다. 팔은 움직이지 않는다. ``False`` 면 컨트롤러 값을 둔다.
            auto_clear_alarms: ``True``(기본)면 **경보가 뜨면 알아서 해제**한다 —
                모션 명령(home/move_to/move_relative/pick_and_place)을 보내기 직전과
                ``wait=True`` 이동이 끝난 직후에 경보를 확인해, 풀 수 있는 경보면
                :meth:`clear_alarms` 를 부르고 stderr 에 한 줄 알린다. 소프트웨어로
                안 풀리는 경보(과열 등)는 같은 경보당 한 번만 알린다.
            _client: Test/advanced seam -- inject a ready (or fake)
                DobotLink client instead of opening a real
                :class:`~dobotkit.link.DobotLinkClient`.
        """
        self._owns_client = _client is None
        if _client is None:
            from dobotkit.link import DobotLinkClient

            _client = DobotLinkClient(host=host, port=ws_port, timeout=timeout).connect()
        self._client = _client
        self._port = port
        self.auto_clear_alarms = bool(auto_clear_alarms)
        self.normalize_frame = bool(normalize_frame)
        # 바닥 하한. 기본은 "auto" — 처음 쓸 때 공구 종류를 읽어 Z_FLOOR_BY_TOOL 에서
        # 고른다. 숫자를 주면 그 값으로 고정하고, None 이면 검사하지 않는다(책상이 아닌
        # 곳에 세웠을 때만 쓸 것). 매트를 깔았으면 그 두께만큼 올려라 — 3mm 매트면 -47.
        self.z_floor = z_floor if (z_floor is None or z_floor == _Z_FLOOR_AUTO) else float(z_floor)
        self._z_floor_warned = False
        self._speed = speed
        self._alarm_settle = 0.3       # 해제 뒤 되읽기까지 기다리는 시간(초)
        self._reported: set = set()    # 이미 알린 '안 풀리는' 경보 코드
        self.cmds = ArmCommands(_client, port if port != "auto" else "")
        self.effector = EffectorGroup(self.cmds)
        self.sensors = SensorGroup(self.cmds)
        self.io = IOGroup(self.cmds)

        if auto_connect:
            self.connect()

    # -- lifecycle -----------------------------------------------------------

    def connect(self) -> None:
        """Resolve ``port="auto"``, connect the arm, and start its command queue."""
        if self._port == "auto":
            ports = self.cmds.search() or []
            if not ports:
                raise DobotConnectionError("no Dobot ports found via DobotLink")
            self.cmds.port_name = _pick_port(ports)
        self.cmds.connect()
        self.cmds.queue_clear()
        self.cmds.queue_start()
        if self.normalize_frame:
            self.apply_frame()
        if self._speed is not None:
            self.set_speed(self._speed)
        # 경보가 이미 걸려 있으면 모션이 조용히 무시된다 — 연결 시점에 바로 처리한다.
        if self.auto_clear_alarms:
            self._auto_clear()
            return
        try:
            active = self.alarms()
        except Exception:  # pragma: no cover - 점검 실패가 연결을 막으면 안 된다
            active = []
        if active:
            warnings.warn(_alarm_report("팔에 경보가 걸려 있어 움직이지 않을 수 있습니다", active),
                          RuntimeWarning, stacklevel=2)

    def apply_frame(self) -> dict:
        """공구 길이와 손실 스텝 임계를 **단언**한다 (연결할 때 자동 호출).

        Lite 는 이 둘을 읽어서 확인할 방법이 없다 — ``GetEndEffectorParams`` 는
        언제나 ``{0,0,0}``, ``GetLostStepValue`` 는 아예 없는 명령이다. 그래서
        비교가 아니라 덮어쓰기로 통일한다. **둘 다 팔을 움직이지 않는다.**

        * 공구 길이 → 93.00mm. 이미 1(흡착)이나 2(집게)면 **그대로 둔다** — 둘은
          길이가 같으므로(실측 +0.0000) 집게 기기에 흡착이라고 적을 이유가 없다.
          길이가 틀린 0·3·4·5 일 때만 :data:`DEFAULT_EFFECTOR_TYPE` 로 고친다.
        * 손실 스텝 임계 → 8°(최민감)

        **홈값은 건드리지 않는다.** 직각 홈의 직교 좌표는 기기마다 다르므로
        (모듈 상단 표 참고) 여기서 쓸 수 있는 공통 상수가 없다. 홈은 기기마다
        한 번 :meth:`set_right_angle_home` 으로 측정해 넣어라 — 그건 팔이
        움직이는 작업이라서 연결할 때 자동으로 하면 위험하다.

        Returns:
            ``{"home": GetHOMEParams 되읽기, "effector_type": 되읽기}``.
            공구 종류 되읽기가 기대값과 다르면 ``RuntimeWarning`` 을 낸다.
        """
        c = self.cmds
        before = c._call("GetEndEffectorType")
        current = before.get("type") if isinstance(before, dict) else before
        if current not in FRAME_EFFECTOR_TYPES:
            c._call("SetEndEffectorType", type=DEFAULT_EFFECTOR_TYPE, isQueued=False)
        try:
            c._call("SetLostStepValue", value=LOST_STEP_DEGREES, isQueued=False)
        except Exception:  # pragma: no cover - 구형 펌웨어는 없을 수 있다
            pass
        home = c._call("GetHOMEParams")
        etype = c._call("GetEndEffectorType")
        # 되읽기가 dict 가 아니면(구형 펌웨어·가짜 클라이언트) 검증은 건너뛴다 —
        # 쓰기는 이미 나갔고, 확인 실패가 연결을 막아서는 안 된다.
        read = etype.get("type") if isinstance(etype, dict) else etype
        if read is not None and read not in FRAME_EFFECTOR_TYPES:
            warnings.warn(f"공구 종류 단언 실패: 기대 {FRAME_EFFECTOR_TYPES} 중 하나, "
                          f"실제 {etype}", RuntimeWarning, stacklevel=2)
        return {"home": home, "effector_type": etype}

    def measure_right_angle_home(self) -> Tuple[float, float, float, float]:
        """모든 관절을 0°(모든 축 직각)로 보내고 그 자리의 직교 좌표를 읽는다.

        **팔이 움직인다.** 관절공간 이동(``MOVJ_ANGLE``)이라 직교 역기구학을
        거치지 않으므로, 컨트롤러가 자기 내부 모델로 계산한 직각 자세의 좌표를
        그대로 알려 준다 — 기기별 링크 길이 차이가 자동으로 반영된다.

        Returns:
            ``(x, y, z, r)``.
        """
        c = self.cmds
        c.set_ptp_cmd(int(PTPMode.MOVJ_ANGLE), 0, 0, 0, 0, wait_finish=True)
        p = c._call("GetPose", isQueued=False)
        if not isinstance(p, dict) or "x" not in p:
            raise RuntimeError(f"GetPose 를 읽을 수 없다: {p!r}")
        return (p["x"], p["y"], p["z"], p["r"])

    def set_right_angle_home(self) -> dict:
        """이 기기의 직각 자세를 측정해 **홈값으로 기록**한다. 기기당 한 번.

        **팔이 움직인다.** :meth:`measure_right_angle_home` 으로 재서
        ``SetHOMEParams`` 에 넣고 되읽어 확인한다. 이후 ``home()``(원점복귀)은
        모든 관절을 0° 로 되돌린다.

        Returns:
            ``{"measured": (x,y,z,r), "home": 되읽기}``.
        """
        x, y, z, r = self.measure_right_angle_home()
        c = self.cmds
        c._call("SetHOMEParams", x=x, y=y, z=z, r=r, isQueued=False)
        home = c._call("GetHOMEParams")
        if isinstance(home, dict) and (abs(home.get("x", x) - x) > 0.01
                                       or abs(home.get("z", z) - z) > 0.01):
            warnings.warn(f"홈값 기록 실패: 기대 x={x} z={z}, 실제 {home}",
                          RuntimeWarning, stacklevel=2)
        return {"measured": (x, y, z, r), "home": home}

    def frame_report(self) -> dict:
        """지금 이 팔의 좌표계 상태를 읽어 사람이 읽을 판정과 함께 돌려준다.

        팔을 움직이지 않는다. 판정 근거는 두 가지다:

        * ``GetEndEffectorType`` — 공구 길이를 정하는 값. 1(흡착)이나 2(집게)면
          된다 — 둘은 길이가 같다. 0·3·4·5 는 길이가 틀리다.
        * ``GetHOMEParams`` — 직각 홈이 적혀 있으면 (x, z) 가 모듈 상단의 띠
          안에 든다. 공장 기본값은 x=200.0 / z=0.0 이라 분명히 밖이다. 기기별로
          정확한 값이 다르므로 **같은지**가 아니라 **띠 안인지**로 본다.
        """
        c = self.cmds
        home = c._call("GetHOMEParams")
        etype = c._call("GetEndEffectorType")
        etype = etype.get("type") if isinstance(etype, dict) else etype
        if not isinstance(home, dict) or "x" not in home:
            return {"home": home, "effector_type": etype, "standard": False,
                    "note": "HOMEParams 를 읽을 수 없다 — 좌표계 상태 판정 불가"}
        x, z = home["x"], home.get("z", 0.0)
        type_ok = etype in FRAME_EFFECTOR_TYPES
        home_ok = (HOME_RIGHT_ANGLE_X_BAND[0] <= x <= HOME_RIGHT_ANGLE_X_BAND[1]
                   and HOME_RIGHT_ANGLE_Z_BAND[0] <= z <= HOME_RIGHT_ANGLE_Z_BAND[1])
        if type_ok and home_ok:
            note = "표준(공구 길이 93.00mm, 모든 축 직각 홈)"
        elif not type_ok:
            note = (f"비표준 — 공구 종류가 {etype} 다(공구 길이가 맞는 값은 "
                    f"{FRAME_EFFECTOR_TYPES}). apply_frame() 으로 통일하라")
        else:
            note = (f"비표준 — 홈이 직각 자세가 아니다(x={x:.4f} z={z:.4f}). "
                    "set_right_angle_home() 으로 이 기기에서 측정해 넣어라(팔이 움직인다)")
        return {
            "home": home,
            "effector_type": etype,
            "standard": bool(type_ok and home_ok),
            "type_ok": bool(type_ok),
            "home_ok": bool(home_ok),
            "note": note,
        }

    def disconnect(self) -> None:
        """Turn the pump off, disconnect the arm, and (if owned) close the client.

        The pump is stopped immediately (``queued=False``) so it never keeps
        running after the arm is released -- ``suck(False)``/``grip(False)`` only
        open the valve, they do not power the pump down.
        """
        try:
            self.effector.pump_off(queued=False)
        except Exception:  # pragma: no cover - teardown must not mask the disconnect
            pass
        try:
            self.cmds.disconnect()
        finally:
            if self._owns_client:
                self._client.close()

    def __enter__(self) -> "MagicianLite":
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop the queue and disconnect, always; never suppress an exception.

        정상 종료(예외 없음)면 **큐가 비기를 먼저 기다린다.** 그러지 않으면
        ``queue_stop()`` 이 아직 실행되지 않은 동작을 잘라 먹는다 — ``with`` 블록
        마지막 줄의 집게/펌프 동작이 "안 되는" 것처럼 보였던 원인이다.
        예외로 빠져나갈 때는 기다리지 않고 바로 멈춘다(그게 안전하다).
        """
        failed = any(e is not None for e in exc)
        if not failed:
            try:
                self.wait()
            except Exception:  # pragma: no cover - teardown must not mask body errors
                pass
        try:
            self.cmds.queue_stop()
        except Exception:  # pragma: no cover - teardown must not mask body errors
            pass
        try:
            self.disconnect()
        except Exception:  # pragma: no cover - teardown must not mask body errors
            pass

    # -- queue ---------------------------------------------------------------

    def wait(self, timeout: float = 30.0) -> bool:
        """큐에 넣은 동작이 **실제로 다 끝날 때까지** 기다린다. 다 됐으면 True.

        ``move_to``/``suck``/``grip`` 은 기본적으로 큐에 넣고 바로 돌아온다
        (``home`` 만 예외). 다음 줄로 넘어가기 전에 꼭 끝나 있어야 하면 이걸 부른다.
        """
        return self.cmds.wait_until_idle(timeout=timeout)

    # -- alarms --------------------------------------------------------------

    def alarms(self) -> List[Alarm]:
        """지금 걸려 있는 경보 목록. 비어 있으면 정상.

        과열(99) 같은 경보는 **모션 명령을 조용히 무시시킨다**(성공을 반환하는데 팔이 안 움직임).
        각 항목은 ``print`` 하면 ``[99] 과열 경보 → 팔 전원을 껐다 켜세요`` 처럼 나온다.
        """
        return decode_alarms(self.cmds.get_alarms_state())

    def clear_alarms(self, *, settle: float = 0.3, clear_queue: bool = False) -> bool:
        """경보를 해제한다. 다 풀렸으면 ``True``, 남은 게 있으면 ``False`` + 경고.

        ``ClearAllAlarmsState``(DobotLab '경보 해제' 버튼과 같음)를 보내고 ``settle`` 초 뒤
        다시 읽어 확인한다. **큐는 기본으로 건드리지 않는다** — ``QueuedCmdClear`` 는 장치
        전역이라, 같은 팔을 쓰는 다른 프로그램(BlockPy Robot 탭 브리지 등)의 남은 동작까지
        지워 버린다. 실측(2026-11-24): 큐를 비우지 않아도 해제 뒤 이동이 정상 재개된다.
        큐에 쌓인 동작을 버리고 싶을 때만 ``clear_queue=True``.

        안 풀리는 경우(경고 메시지에 대처가 나온다):

        * 축 한계·스텝 손실 — 한계에 걸린 자리에 그대로 있으면 곧바로 다시 걸린다.
          팔을 작업 범위 안쪽으로 옮긴 뒤 다시 부른다.
        * 과열(99)·파일시스템 — 소프트웨어로 안 풀린다. 팔 전원을 껐다 켠다.
        """
        remaining = self._clear(settle, clear_queue)
        if remaining:
            warnings.warn(_alarm_report("경보가 해제되지 않았습니다", remaining),
                          RuntimeWarning, stacklevel=2)
            return False
        return True

    def _clear(self, settle: float, clear_queue: bool = False) -> List[Alarm]:
        """해제 → (선택) 큐 비우고 재시작 → ``settle`` 초 뒤 되읽기. 남은 경보를 돌려준다."""
        self.cmds.clear_all_alarms_state()
        if clear_queue:
            self.cmds.queue_clear()
            self.cmds.queue_start()
            self.cmds._last_queued = 0  # 비운 큐를 wait() 가 하염없이 기다리지 않게
        if settle > 0:
            time.sleep(settle)
        return self.alarms()

    def _auto_clear(self) -> None:
        """auto_clear_alarms 의 본체. **어떤 실패도 모션을 막지 않는다**(점검은 덤이다)."""
        if not self.auto_clear_alarms:
            return
        try:
            active = self.alarms()
            if not active:
                self._reported.clear()
                return
            if all(a.action == "restart" for a in active):
                remaining = active        # 풀 수 없는 것만 있으면 해제를 반복하지 않는다
            else:
                remaining = self._clear(self._alarm_settle)
                cleared = [a for a in active if a.code not in {r.code for r in remaining}]
                if cleared:
                    _say("경보를 자동 해제했습니다: "
                         + ", ".join(f"[{a.code}] {a.message}" for a in cleared))
            new = [a for a in remaining if a.code not in self._reported]
            if new:
                self._reported.update(a.code for a in new)
                _say(_alarm_report("경보가 자동으로 풀리지 않습니다", new))
        except Exception:  # pragma: no cover - 점검 실패는 조용히 넘어간다
            pass

    def check_alarms(self) -> None:
        """경보가 걸려 있으면 :class:`~dobotkit.exceptions.DobotAlarmError` 를 던진다.

        "명령은 성공했는데 팔이 안 움직이는" 상황을 예외로 바꿔 잡고 싶을 때 쓴다.
        """
        active = self.alarms()
        if active:
            raise DobotAlarmError([a.code for a in active],
                                  _alarm_report("팔에 경보가 걸려 있습니다", active))

    # -- pose / speed ------------------------------------------------------

    def get_pose(self) -> Any:
        """Read the current Cartesian + joint pose."""
        return self.cmds.get_pose()

    def set_speed(self, percent: Optional[float] = None, acceleration: Optional[float] = None,
                  *, velocity: Optional[float] = None) -> None:
        """이동 속도를 **최대 속도의 percent%** 로 맞춘다(1~100). 가속도는 따로 줄 수 있다.

        100% = 직선 이동 약 300mm/s. 50% 면 약 150mm/s.

        Lite 의 실제 속도는 세 값의 곱이다(2026-11-24 실측):
        ``절대값(PTPCoordinate/PTPJoint) × PTPCommon 비율% × ArmSpeedRatio(type 1)%``.
        여기서는 절대값을 공장 기본값으로, ArmSpeedRatio 를 100% 로 고정하고
        PTPCommon 비율만 ``percent`` 로 바꾼다. 그래서 숫자 하나로 속도가 정해지고,
        앞 프로그램이 무엇을 남겼든 결과가 같다.

        ※ 0.2.x 까지는 ``set_speed(v, a)`` 가 v 를 비율(%)과 절대값(mm/s) 양쪽에 넣어
        ``set_speed(50, 50)`` 이 약 25mm/s 였다. 이제는 약 150mm/s 다.
        """
        if percent is None:
            percent = velocity          # 예전 키워드 set_speed(velocity=..., acceleration=...) 호환
        if percent is None:
            raise DobotValueError("set_speed: 속도(%)를 주세요 — 예: arm.set_speed(50)")
        accel = percent if acceleration is None else acceleration
        for name, v in (("percent", percent), ("acceleration", accel)):
            if not 1 <= float(v) <= 100:
                raise DobotValueError(f"set_speed: {name} 는 1~100 이어야 합니다 (받은 값 {v})")
        self.cmds.set_ptp_coordinate_params(_XYZ_VEL, _XYZ_ACC, r_velocity=_R_VEL,
                                            r_acceleration=_R_ACC)
        self.cmds.set_ptp_joint_params(_JOINT_VEL, _JOINT_ACC)
        self.cmds.set_arm_speed_ratio(100, type=1)
        self.cmds.set_ptp_common_params(float(percent), float(accel))

    def get_speed(self) -> dict:
        """지금 컨트롤러의 실제 속도 설정을 읽는다.

        ``percent`` 는 PTPCommon 비율 × ArmSpeedRatio 를 곱한 **실효 비율**이고,
        ``xyz_mm_s`` 는 그걸 절대값에 곱한 직선 이동 속도(mm/s)다.
        """
        common = self.cmds.get_ptp_common_params() or {}
        ratio = self.cmds.get_arm_speed_ratio(type=1) or {}
        coord = self.cmds.get_ptp_coordinate_params() or {}
        arm_pct = float(ratio.get("value", 100))
        pct = float(common.get("velocityRatio", 0)) * arm_pct / 100
        return {
            "percent": pct,
            "acceleration": float(common.get("accelerationRatio", 0)),
            "arm_ratio": arm_pct,
            "xyz_mm_s": float(coord.get("xyzVelocity", 0)) * pct / 100,
        }

    # -- homing --------------------------------------------------------------

    def home(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        z: Optional[float] = None,
        r: Optional[float] = None,
        *,
        wait: bool = True,
    ) -> Optional[int]:
        """Run the homing routine. **좌표를 주지 않으면 컨트롤러에 저장된 홈을 쓴다.**

        왜 바뀌었나 (2026-11-01 현장 보고 · 0.2.2)
        -----------------------------------------
        예전에는 x/y/z/r 기본값이 ``200, 0, 0, 0`` 이어서 ``home()`` 을 부를 때마다
        **``SetHOMEParams`` 로 홈을 그 좌표로 덮어썼다.** 그래서 선생님이 코디니에서
        초기 위치를 따로 지정해도 수업 중 첫 ``home()`` 한 번에 풀려 버렸다
        ("초기 위치를 특정 좌표로 재지정하려 했으나 설정이 유지되지 않고 풀림").

        지금은 좌표를 **하나도 주지 않으면 홈 설정을 건드리지 않고** 원점복귀만 한다.
        일부만 주면 나머지는 지금 저장된 값을 그대로 둔다(그 축만 바꾼다).
        홈 자체를 바꾸려면 :meth:`set_home` 을 쓰거나 좌표를 넘겨라 — 그 값은
        컨트롤러에 남으므로 다음 ``home()`` 부터 적용된다.

        ``wait`` 가 True(기본)면 ``isWaitForFinish=true`` 를 보내 DobotLink 가
        원점복귀가 물리적으로 끝날 때까지 막는다.
        """
        self._auto_clear()
        if any(v is not None for v in (x, y, z, r)):
            self.set_home(x, y, z, r)
        idx = self.cmds.set_home_cmd(queued=True, wait_finish=wait)
        if wait:
            self._auto_clear()
        return idx

    def set_home(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        z: Optional[float] = None,
        r: Optional[float] = None,
    ) -> None:
        """원점복귀가 찾아갈 **홈 좌표를 바꾼다**(컨트롤러에 저장된다).

        주지 않은 축은 지금 자리 값을 그대로 쓴다. 되돌리려면 공장 기본값
        ``set_home(200, 0, 0, 0)`` 을 넣으면 된다.
        """
        if None in (x, y, z, r):
            # 빠진 축은 지금 자리에서 읽어 채운다 — 그러지 않으면 0 으로 덮여 버린다.
            cur = {}
            try:
                pose = self.get_pose() or {}
                if isinstance(pose, dict):
                    cur = pose
            except Exception:  # pragma: no cover - 자리를 못 읽으면 공장 기본값으로 채운다
                cur = {}
            x = x if x is not None else float(cur.get("x", 200))
            y = y if y is not None else float(cur.get("y", 0))
            z = z if z is not None else float(cur.get("z", 0))
            r = r if r is not None else float(cur.get("r", 0))
        # 홈도 바닥 아래로는 못 넣는다 — 원점복귀마다 책상을 찍게 된다.
        z = self._clamp_z(z, "home")
        self.cmds.set_home_params(x, y, z, r, queued=True)

    # -- moves -----------------------------------------------------------------

    def _resolve_z_floor(self) -> Optional[float]:
        """``z_floor="auto"`` 를 공구 종류로 풀어 숫자로 바꾼다 (한 번만).

        왜 생성자가 아니라 **처음 쓸 때** 푸는가 — ``auto_connect=False`` 로 만들어
        두고 나중에 연결하는 쓰임이 있어서, 생성 시점에는 공구를 읽을 수 없다.
        """
        if self.z_floor != _Z_FLOOR_AUTO:
            return self.z_floor
        tool = None
        try:
            got = self.cmds._call("GetEndEffectorType", isQueued=False)
            tool = got.get("type") if isinstance(got, dict) else got
        except Exception:  # pragma: no cover - 못 읽으면 안전한 쪽으로 간다
            tool = None
        if tool in Z_FLOOR_BY_TOOL:
            self.z_floor = Z_FLOOR_BY_TOOL[tool]
        else:
            self.z_floor = Z_FLOOR_FALLBACK
            _say("공구 종류를 읽지 못해(%r) 바닥 하한을 안전한 쪽 %.1f 로 둡니다. "
                 "흡착컵이면 집기가 안 될 수 있으니 MagicianLite(z_floor=-50) 처럼 "
                 "직접 주세요." % (tool, self.z_floor))
        return self.z_floor

    def _clamp_z(self, z: float, what: str = "이동") -> float:
        """바닥 하한보다 낮은 z 를 하한으로 **잘라낸다**. 예외는 던지지 않는다.

        왜 잘라내는가와 공구별 값은 모듈 상단 :data:`Z_FLOOR_BY_TOOL` 주석에 적어 뒀다.
        경고는 **처음 한 번만** 낸다 — 제스처 조종은 1초에 여러 번 부르므로
        매번 찍으면 출력창이 경고로 덮여 정작 학생 코드의 출력이 안 보인다.
        """
        floor = self._resolve_z_floor()
        if floor is None or z >= floor:
            return z
        self.z_floor = floor
        if not self._z_floor_warned:
            self._z_floor_warned = True
            _say("%s: z=%.1f 는 바닥(%.1f)보다 낮아서 바닥에서 멈춥니다. "
                 "더 내려가면 팔이 책상을 밀어 본체가 들립니다. "
                 "책상이 아닌 곳에 세웠거나 매트를 깔았으면 "
                 "MagicianLite(z_floor=...) 로 바꾸세요."
                 % (what, z, floor))
        return floor

    def move_to(
        self, x: float, y: float, z: float, r: float = 0, *,
        mode: int = PTPMode.MOVL_XYZ, wait: bool = True,
    ) -> Optional[int]:
        """Move to an absolute Cartesian pose (defaults to a straight-line move).

        **기본으로 기다린다**(``wait=True``, 0.2.3~): 이 줄에서 팔이 도착한 뒤 다음 줄로
        넘어간다. DobotLink 에 ``isWaitForFinish=true`` 를 보내 물리적으로 끝날 때까지 막는다.
        여러 점을 멈춤 없이 이어 가고 싶을 때만 ``wait=False``(큐에만 넣고 바로 반환).
        """
        self._auto_clear()
        z = self._clamp_z(z, "move_to")
        idx = self.cmds.set_ptp_cmd(mode, x, y, z, r, queued=True, wait_finish=wait)
        if wait:
            self._auto_clear()  # 한계에 걸려 끝났으면 다음 줄이 막히지 않게
        return idx

    def move_relative(
        self, dx: float = 0, dy: float = 0, dz: float = 0, dr: float = 0, *, wait: bool = True
    ) -> Optional[int]:
        """Move by a relative Cartesian offset (straight-line increment). 기본으로 기다린다.

        ★ 내려가는 이동(``dz < 0``)일 때만 지금 높이를 읽어 **바닥 하한**에 맞춰
        ``dz`` 를 줄인다. 이게 가장 중요한 지점이다 — 제스처 조종이
        ``move_relative(0, 0, -15)`` 를 손짓마다 반복하므로, 하한이 없으면 z 가
        끝없이 내려가 팔이 책상을 밀고 본체가 들린다. 올라가는 이동은 읽지 않는다
        (제스처 반응이 느려지지 않게).
        """
        self._auto_clear()
        if dz < 0 and self._resolve_z_floor() is not None:
            here = self.cmds.get_pose()
            if isinstance(here, dict) and "z" in here:
                allowed = self._clamp_z(here["z"] + dz, "move_relative") - here["z"]
                dz = min(0.0, allowed)
                if dz == 0.0:
                    # 이미 바닥이다. 수평 성분만 남으면 그것만 보낸다.
                    if dx == 0 and dy == 0 and dr == 0:
                        return None
        idx = self.cmds.set_ptp_cmd(
            PTPMode.MOVL_XYZ_INC, dx, dy, dz, dr, queued=True, wait_finish=wait
        )
        if wait:
            self._auto_clear()
        return idx

    # -- effector aliases --------------------------------------------------

    def suck(self, on: bool, *, wait: bool = True, settle: float = EFFECTOR_SETTLE) -> Optional[int]:
        """흡착 켜기(잡기, ``on=True``) / 끄기(놓기). **기본으로 기다린다.**

        잡거나 놓은 동작이 실행된 뒤 ``settle`` 초 머문다(공기 압력이 차야 실제로 잡히고,
        빠져야 놓인다). 그래서 바로 다음 줄에서 들어 올려도 덜 잡힌 채 들리지 않는다.
        ``wait=False`` 면 예전처럼 큐에만 넣고 바로 반환한다(settle 도 안 넣는다).
        """
        return self._effector(self.effector.suck, on, wait, settle)

    def grip(self, on: bool, *, wait: bool = True, settle: float = EFFECTOR_SETTLE) -> Optional[int]:
        """집게 닫기(``on=True``) / 열기. **기본으로 기다린다** — :meth:`suck` 과 같다."""
        return self._effector(self.effector.grip, on, wait, settle)

    def servo(self, index: int, angle: float, *, wait: bool = True) -> Optional[int]:
        """끝단 서보 ``index`` 를 ``angle`` 도로. 기본으로 기다린다."""
        idx = self.effector.servo(index, angle)
        if wait:
            self.wait()
        return idx

    def _effector(self, fn, on: bool, wait: bool, settle: float) -> Optional[int]:
        idx = fn(bool(on))
        if wait:
            self.wait()
            # 큐가 빈 뒤에 머문다. 큐 안의 SetWAITCmd 는 안 된다 — 큐 인덱스는 명령이
            # *시작될 때* 올라가서 wait() 가 대기 명령 시작 시점에 풀린다(실측: 0.5s 설정에
            # 0.32s 반환). 다음 줄의 명령은 아직 안 보냈으니 여기서 쉬는 것이 곧 팔이 머무는 것.
            if settle and settle > 0:
                time.sleep(settle)
        return idx

    def pump_off(self, *, wait: bool = True) -> None:
        """Stop the air pump so it goes quiet (see :meth:`EffectorGroup.pump_off`).

        ``suck(False)``/``grip(False)`` release the object but leave the pump
        running; call this to power the pump down.

        **``wait=True`` (default) 는 앞의 동작이 다 끝날 때까지 기다린 뒤 끈다.**
        수업 코드는 모두 ``팔.pump_off()`` 로 끝나므로, 여기서 기다려 주면
        "집게를 한 번 열고 닫는" 코드가 큐만 채우고 끝나 버리는 일이 없어진다
        (2026-11-01 실측 — 이게 "그리퍼가 작동 안 함"의 정체였다).

        비상정지처럼 **당장** 멈춰야 할 때는 ``wait=False`` 로 부른다.
        """
        if wait:
            self.wait()
        self.effector.pump_off()

    # -- pick and place --------------------------------------------------------

    def pick_and_place(
        self, src: Point, dst: Point, z_safe: float, settle_ms: int = 200
    ) -> None:
        """Pick an object at ``src`` and place it at ``dst``.

        The classic eight-step cycle, all queued so it runs as one program:
        travel above the source at ``z_safe``, descend to the source, turn
        the suction cup ON and settle, lift back to ``z_safe``, travel above
        the destination, descend, turn the suction cup OFF and settle, lift
        back to ``z_safe``. Each move sends ``isWaitForFinish=true`` so
        DobotLink blocks until it physically completes before the next step is
        sent -- the steps execute sequentially without overlap, and the call
        blocks until the final move completes.
        """
        self._auto_clear()
        sx, sy, sz = src
        dx, dy, dz = dst
        sz = self._clamp_z(sz, "pick_and_place 집는 높이")
        dz = self._clamp_z(dz, "pick_and_place 놓는 높이")
        z_safe = self._clamp_z(z_safe, "pick_and_place 이동 높이")
        m = PTPMode.MOVL_XYZ
        self.cmds.set_ptp_cmd(m, sx, sy, z_safe, 0, wait_finish=True)
        self.cmds.set_ptp_cmd(m, sx, sy, sz, 0, wait_finish=True)
        self.cmds.set_suction_cup(True, True)
        self.cmds.set_wait_cmd(settle_ms)
        self.cmds.set_ptp_cmd(m, sx, sy, z_safe, 0, wait_finish=True)
        self.cmds.set_ptp_cmd(m, dx, dy, z_safe, 0, wait_finish=True)
        self.cmds.set_ptp_cmd(m, dx, dy, dz, 0, wait_finish=True)
        self.cmds.set_suction_cup(True, False)
        self.cmds.set_wait_cmd(settle_ms)
        self.cmds.set_ptp_cmd(m, dx, dy, z_safe, 0, wait_finish=True)


def _say(text: str) -> None:
    """학생 출력창에 보이도록 stderr 로 한 줄(또는 여러 줄) 알린다."""
    print(f"[dobotkit] {text}", file=sys.stderr, flush=True)


def _alarm_report(title: str, alarms: List[Alarm]) -> str:
    """경보 목록을 사람이 읽을 여러 줄 메시지로."""
    return title + ":\n" + "\n".join(f"  {a}" for a in alarms)


def _pick_port(ports: list) -> str:
    """DobotLink 가 찾아 준 포트 목록에서 **팔로 보이는 것**을 고른다.

    예전에는 ``ports[0]`` 을 그냥 집었다. 교실 PC 에는 팔 말고도 Magic Box·
    Magician Go 같은 장치가 같이 꽂혀 있어서, 첫 번째가 팔이 아니면 엉뚱한
    포트로 연결을 시도했다(2026-11-01). 이름으로 먼저 걸러 보고, 못 가리면
    예전처럼 첫 번째를 쓴다.
    """
    def text(p: dict) -> str:
        return " ".join(
            str(p.get(k, "")) for k in ("deviceName", "deviceType", "productName", "description")
        ).lower()

    for want in ("magicianlite", "magician lite", "magician"):
        for p in ports:
            if want in text(p):
                return p["portName"]
    # 이름으로 못 가리면 Bluetooth 직렬 링크는 건너뛴다 — 팔은 USB 로 붙는다
    # (2026-11-24: Bluetooth COM10 을 먼저 집어 연결에 실패했다).
    wired = [p for p in ports if "bluetooth" not in text(p)]
    return (wired or ports)[0]["portName"]
