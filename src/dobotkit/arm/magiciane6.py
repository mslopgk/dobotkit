"""High-level Dobot Magician E6 arm over the V4 controller's TCP/IP interface.

:class:`MagicianE6` is the E6 counterpart of
:class:`~dobotkit.arm.magicianlite.MagicianLite`. **메서드 이름과 인자 순서를 Lite 와
맞췄다** -- ``connect`` / ``home`` / ``move_to`` / ``move_relative`` /
``pick_and_place`` / ``grip`` / ``set_speed`` / ``clear_alarms`` / ``get_pose``.
그래서 수업 코드와 AI 도우미 스킬이 기기가 바뀌어도 대부분 그대로 돌아간다.
**다만 완전히 같지는 않다** -- 차이는 :data:`LITE_DIFFERENCES` 에 모아 뒀다.

왜 Lite 코드를 재사용하지 못하는가
-----------------------------------
완전히 다른 제품군이다. Lite 는 **DobotLink**(로컬 WebSocket JSON-RPC)를 거치는
4축 팔이고, E6 는 **V4 컨트롤러의 TCP 소켓 텍스트 프로토콜**을 쓰는 6축 팔이다.
공통 코드가 한 줄도 없어서 별도 모듈이다.

====================  ==========================  ==========================
항목                  Magician Lite               Magician E6
====================  ==========================  ==========================
축                    4 (x, y, z, r)              6 (J1~J6 / X,Y,Z,Rx,Ry,Rz)
경로                  DobotLink ws://:9090        TCP 29999 (대시보드)
가반하중 / 반경       250g / 340mm                750g / 450mm
안전장치              없음 (라이브러리가 막는다)  충돌감지 + EMO
====================  ==========================  ==========================

프로토콜 근거 (2026-12-10 공식 소스에서 직접 확인)
---------------------------------------------------
Dobot 공식 ``TCP-IP-Python-V4`` 의 ``dobot_api.py``(MIT) 와 그 예제
``DobotDemo.py`` 에서 **실제 전송 문자열을 그대로 읽어** 맞췄다. 특히:

* **직교/관절 목표는 이름 있는 묶음으로 보낸다** -- ``MovL(pose={x,y,z,rx,ry,rz})``
  ``MovJ(joint={j1,...,j6})``. ★ 위치 인자 뒤에 좌표모드 숫자를 붙이는 형태가
  **아니다.** (0.3.0 초판이 그렇게 보냈다 -- 실기에서 전부 거부될 형식이었다.)
* **상대이동은 위치 인자다** -- ``RelMovLUser(dx,dy,dz,drx,dry,drz)``.
* ``GetPose()`` ``GetAngle()`` ``RobotMode()`` ``ClearError()`` ``EnableRobot()``
  ``SpeedFactor(n)`` ``AccJ(n)`` ``AccL(n)`` ``ToolDOInstant(i,s)``
  ``DOInstant(i,s)`` ``DI(i)`` ``Stop()`` ``GetErrorID()``
  ``SetCollisionLevel(n)`` ``GetCurrentCommandID()`` -- 전부 확인됨.
* **``Sync()`` 는 V4 래퍼에 없다.** 구형 CR 문서에는 포트 30003 명령으로 나오지만
  V4 소스에는 없고, 공식 예제도 쓰지 않는다. 그래서 완료 판정을 Sync 로 하지 않는다.
* **완료 판정은 공식 예제 방식을 따른다** (``DobotDemo.RunPoint``): 모션 명령의
  응답에서 **큐 ID** 를 받아 두고, ``RobotMode()`` 가 5(활성·대기)이고
  ``GetCurrentCommandID()`` 가 그 ID 에 도달할 때까지 기다린다. 예제는 피드백
  포트(30004, 1440바이트 구조체)에서 그 ID 를 읽지만, 같은 값을 대시보드
  ``GetCurrentCommandID()`` 로도 읽을 수 있어 **소켓 하나로** 끝낸다(numpy 불필요).

그 패키지를 **의존하지는 않는다** -- 표준 ``socket`` 으로 직접 말한다. 이유 둘:
(1) 번들에 새 의존성을 넣지 않는다, (2) 그 래퍼에는 실제 버그가 있다
(``SetOutputBool`` 이 ``GetInputFloat`` 문자열을 보내고, ``wait_reply`` 의
``finally: return`` 이 예외를 삼키며, ``recv(1024)`` 가 긴 응답을 자른다).
다만 **명령마다 잠금을 잡는 규율은 그대로 가져왔다**(``sendRecvMsg`` 의
``with self.__globalLock``) -- 아래 :meth:`_send` 참고.

⚠️⚠️ 실기 검증 상태 (2026-12-10) ⚠️⚠️
---------------------------------------
**이 모듈은 아직 실물 E6 에서 한 줄도 돌려 보지 않았다.** 문서와 공식 소스만 보고
썼다. 와이어 형식은 공식 소스와 글자 단위로 맞췄지만, **좌표가 실제로 그 자리인지는
실물만 답할 수 있다.** 확인해야 할 것은 :data:`UNVERIFIED` 에 있다.
"""
from __future__ import annotations

import math
import socket
import sys
import threading
import time
from typing import Any, List, Optional, Tuple

from dobotkit.exceptions import DobotConnectionError, DobotValueError

__all__ = ["MagicianE6"]

# ---------------------------------------------------------------------------
# 실기 검증이 필요한 항목 -- 실물이 오면 이 목록을 들고 하나씩 지워라.
# ---------------------------------------------------------------------------
UNVERIFIED: Tuple[str, ...] = (
    "집게/흡착 제어 -- ToolDO 몇 번 핀인지. 공식 소스에 공구 전용 명령이 없어서 "
    "배선에 달렸다. 2026-12-16 실기에서도 여기까지는 확인하지 못했다.",
    "작업 범위 한계 -- 닿는 최대·최소 거리를 재지 않았다.",
    "작업면이 로봇 좌표에서 평평한지 -- 바닥 높이를 x=300 y=0 한 점에서만 쟀다.",
)

# 2026-12-10 재조사에서 **확인되어 미검증 목록에서 빠진** 것들. 근거를 남겨 둔다.
SETTLED: Tuple[str, ...] = (
    "★ 2026-12-16 **실기 검증**(국립부산과학관 설치기). 와이어 형식·완료 판정·"
    "순기구학이 전부 실제로 통했다. MovL(pose={...}) 로 보낸 좌표에 정확히 도착했고, "
    "MovJ(joint={...}) 로 홈 복귀했으며, RelMovLUser 상대 이동도 그대로 먹었다.",
    "완료 판정(RobotMode==5 + GetCurrentCommandID >= 발급 ID)이 실기에서 정확했다. "
    "모션 직후 0.3초에 이미 모드 7 이었으므로, **상태만 봤다면 움직이기도 전에 "
    "'끝났다' 고 답했을 것**이다. 큐 ID 를 같이 보는 설계가 맞았다.",
    "PositiveKin 이 **예측한 좌표와 실제 도착 좌표가 소수점까지 같았다** "
    "(관절 0도 -> x -0.0 / y -150.8 / z 615.2). 관절 이동의 바닥 사전 차단이 "
    "실제로 동작한다는 뜻이다.",
    "공구 자세 rx=180 ry=0 이 '공구가 아래를 본다' 가 맞다(육안 확인). "
    "TOOL_DOWN_RX 가정이 옳았다.",
    "PowerOn 없이 EnableRobot 만으로 0.6초 만에 모드 4 -> 5 가 됐다.",
    "기본 IP 는 기기마다 다르다 -- 그 설치기는 **192.168.1.20** 이었다(문서가 말하는 "
    "192.168.5.x 가 아니다). ip 를 필수 인자로 둔 판단이 옳았다.",
    "GetErrorID 응답은 문서의 중첩 형식이 아니라 **평평한 목록**이다: "
    "0,{[1537,1684]},GetErrorID(); 경보가 없으면 0,{[]} 다.",
    "오류 설명은 HTTP 22000 에서 한국어/영어로 받아올 수 있다 "
    "(/interface/language 로 언어 지정 후 /protocol/getAlarm).",

    "와이어 형식 -- MovL(P)/MovJ(P) 의 P 는 'pose = {x,y,z,rx,ry,rz}' 또는 "
    "'joint = {j1..j6}'. 공식 규격 V4.6.6 원문 + 공식 dobot_api.py + E6 전용 "
    "커뮤니티 SDK(DobotTCP) 세 곳이 일치한다.",
    "Sync() 는 V4 에 없다 -- 규격 V4.6.6 전문(167쪽)에서 'Sync' 는 전부 "
    "컨베이어(StartSyncCnv/StopSyncCnv)였다. 완료 판정은 큐 ID 방식뿐이다.",
    "완료 판정 -- RobotMode()==5 이고 GetCurrentCommandID() >= 모션 응답의 "
    "ResultID. E6 전용 SDK 도 똑같이 '>=' 를 쓴다(폴링 0.05초, 시간제한 30초).",
    "PowerOn 은 E6 에서 필요 없다 -- E6 전용 SDK 의 주석: 'This seems to do "
    "nothing for the Magician E6'. 공식 예제도 부르지 않는다.",
    "작업영역을 '정하는' TCP 명령은 없다 -- SetSafeArea·SetLimitPose 류는 규격에 "
    "존재하지 않는다. SetSafeWallEnable[1,8]·SetWorkZoneEnable[1,6] 은 "
    "DobotStudio Pro 에서 미리 그려 둔 것을 켜고 끄는 것뿐이다. "
    "→ 라이브러리의 z 하한은 계속 필요하다.",
    "E6 는 세이프스킨이 없고 SetToolPower 도 지원하지 않는다(규격 명시). "
    "둘 다 쓰지 않는다. 기기 종류 코드는 150 = Magician E6.",
)

# Lite 와 **다른** 점. 스킬·문서가 "완전히 같다" 고 말하지 않게 하려고 여기 모은다.
LITE_DIFFERENCES: Tuple[str, ...] = (
    "home() -- Lite 는 좌표를 주면 컨트롤러의 저장된 홈을 바꾸고 원점복귀를 한다. "
    "E6 는 그런 명령이 대시보드에 없어서, 좌표를 주면 그냥 그 자리로 이동하고 "
    "좌표를 안 주면 모든 관절 0도 자세로 간다.",
    "move_joints() -- 6축에만 있다. 바닥 하한은 컨트롤러 순기구학(PositiveKin)으로 "
    "미리 계산해 막지만, 관절 각도는 잘라낼 수 없어 **예외를 던진다**(직교 이동은 "
    "잘라낸다). 순기구학을 못 쓰는 컨트롤러면 사후 경고로 물러선다.",
    "move_to() -- Lite 의 mode= 인자가 없다. E6 는 항상 직선(MovL)이다. "
    "대신 rx=/ry= 로 공구 자세를 줄 수 있다.",
    "흡착 -- E6 에는 에어펌프가 없다. suck() 은 grip() 과 같은 디지털 출력이고 "
    "pump_off() 는 아예 없다.",
)

DASHBOARD_PORT = 29999   # 명령 + 응답 (ErrorID,{value},Cmd();)
FEEDBACK_PORT = 30004    # 8ms 주기 1440바이트 구조체 -- 이 모듈은 쓰지 않는다

# RobotMode() 가 돌려주는 값. 공식 dobot_api.py docstring 에서 그대로 옮겼다.
MODE_INIT, MODE_BRAKE_OPEN, MODE_POWEROFF = 1, 2, 3
MODE_DISABLED, MODE_ENABLE, MODE_BACKDRIVE = 4, 5, 6
MODE_RUNNING, MODE_SINGLE_MOVE, MODE_ERROR = 7, 8, 9
MODE_PAUSE, MODE_COLLISION = 10, 11

MODE_NAMES = {
    MODE_INIT: "초기화", MODE_BRAKE_OPEN: "브레이크 해제", MODE_POWEROFF: "전원 꺼짐",
    MODE_DISABLED: "비활성(Enable 필요)", MODE_ENABLE: "활성·대기",
    MODE_BACKDRIVE: "직접교시", MODE_RUNNING: "실행중(큐)",
    MODE_SINGLE_MOVE: "단독이동중(jog)", MODE_ERROR: "오류",
    MODE_PAUSE: "일시정지", MODE_COLLISION: "충돌감지",
}

# 사람이 치워야 하는 상태. 여기 걸리면 기다리기를 그만두고 알린다.
_BAD_MODES = (MODE_ERROR, MODE_COLLISION)

# "공구가 아래를 본다" 고 보는 자세. ⚠️ 미검증 -- UNVERIFIED 참고.
TOOL_DOWN_RX = 180.0
TOOL_DOWN_RY = 0.0

# 관절 한계 (제품 규격표). move_joints 가 보내기 전에 막는다.
JOINT_LIMITS: Tuple[float, ...] = (360.0, 135.0, 154.0, 160.0, 173.0, 360.0)

# 바닥 하한 -- **2026-12-16 실기 실측** (국립부산과학관 설치기, x=300 y=0).
#
# 재는 법: z 300 -> 200 -> 100 -> 90 으로 내리며 매 단계 눈으로 확인했고,
# z=90 에서 틈이 3~5mm 남았다. **닿기 전에 멈췄다** -- 눌러서 재지 않았다.
# 그래서 작업면은 z 85~87 이고, 안전한 쪽(높은 쪽)으로 87 을 쓴다.
#
# ★ Lite 와 값이 완전히 다르다(Lite 는 흡착 -50 / 집게 0). E6 는 받침판 위에
#   올라가 있어서 작업면이 로봇 원점보다 한참 위다. **Lite 값을 가져오지 마라.**
#
# ⚠️ 이 값은 **그 설치기에서 잰 것**이다. 다른 자리에 설치한 E6 는 다시 재야 한다
#   (받침판 두께·책상 높이가 바뀌면 그대로 바뀐다). 재는 법은 위와 같다.
#
# ★ 왜 라이브러리가 막는가 -- 공식 V4 프로토콜에 **작업영역을 제한하는 명령이 없다.**
# 2026-12-10 공식 소스와 프로토콜 문서를 전수 확인했다: SetSafeArea·SetLimitPose
# 같은 것은 존재하지 않고, 있는 것은 SetCollisionLevel(민감도)과
# SetSafeSkin(해당 하드웨어 필요)뿐이다. 그래서 Lite 와 똑같이 클라이언트가 막는다.
Z_FLOOR_MEASURED = 87.0

# 하위 호환 -- 0.3.0/0.3.1 에서 쓰던 이름. 값이 바뀌었다는 것이 요점이다.
Z_FLOOR_UNMEASURED = Z_FLOOR_MEASURED

EFFECTOR_SETTLE = 0.5    # 집게가 닫히고 열릴 시간(초). Lite 와 같은 값.
_RECV_CHUNK = 4096
_POLL = 0.05             # 완료 판정 폴링 간격(초)
Point = Tuple[float, float, float]


def _say(text: str) -> None:
    """학생 출력창에 보이도록 stderr 로 알린다. Lite 와 같은 형식."""
    print(f"[dobotkit] {text}", file=sys.stderr, flush=True)


def _fmt6(values) -> str:
    """여섯 개 값을 V4 가 받는 ``{a,b,c,d,e,f}`` 묶음 문자열로."""
    return "{" + ",".join(f"{float(v):f}" for v in values) + "}"


class MagicianE6:
    """Ergonomic high-level control of a Dobot Magician E6 (V4 controller) over TCP.

    ⚠️ 실물 검증 전이다. 모듈 docstring 과 :data:`UNVERIFIED` 를 먼저 읽어라.
    """

    def __init__(
        self,
        ip: str,
        *,
        port: int = DASHBOARD_PORT,
        timeout: float = 10.0,
        auto_connect: bool = True,
        auto_enable: bool = True,
        auto_clear_alarms: bool = True,
        z_floor: Optional[float] = Z_FLOOR_MEASURED,
        speed: Optional[float] = 50,
        collision_level: Optional[int] = None,
        tool_do_index: int = 1,
        quiet: bool = False,
        _sock: Optional[Any] = None,
    ) -> None:
        """Create a MagicianE6.

        Args:
            ip: 로봇의 IP. **기본값을 두지 않는다** -- 문서에 로봇 자신의 기본 IP 가
                없고 공식 예제끼리도 다르다. DobotStudio Pro 연결 화면이나 기기
                라벨에서 확인해 그대로 넣어라.
            port: 대시보드 포트(기본 29999).
            timeout: 소켓 연결·응답 대기 초.
            auto_connect: ``True``(기본)면 생성할 때 :meth:`connect` 한다.
            auto_enable: ``True``(기본)면 연결 직후 :meth:`enable` 한다. E6 는
                ``EnableRobot()`` 전에는 **오류도 없이 그냥 안 움직인다** -- 교실에서
                제일 손 못 쓰는 증상이라 기본으로 켠다.
            auto_clear_alarms: ``True``(기본)면 모션 전에 오류 상태를 확인해 풀 수
                있으면 :meth:`clear_alarms` 를 부른다.
            z_floor: 바닥 하한. ⚠️ **E6 에서는 측정된 적이 없다**(기본 0.0 은 안전한
                쪽 추정값). ``None`` 이면 검사하지 않는다 -- 책상이 아닌 곳에 세웠을
                때만 쓸 것. 관절 이동(:meth:`move_joints`)은 **미리** 막지 못한다.
            speed: 연결할 때 맞출 전역 속도비(%, 1~100). ``None`` 이면 컨트롤러 값을
                그대로 둔다. 컨트롤러는 직전 소프트웨어가 남긴 속도를 기억한다.
            collision_level: 주면 연결할 때 충돌감지 민감도를 맞춘다(0 끄기, 1~5).
                **E6 의 진짜 하드웨어 보호장치**다 -- 바닥 하한이 미검증인 동안
                3 정도를 주는 것을 권한다. ``None``(기본)이면 건드리지 않는다.
            tool_do_index: 집게를 물린 **공구단 디지털 출력 번호**. 공식 소스에 집게
                전용 명령이 없어서 ``ToolDO`` 로 제어한다. ⚠️ 배선에 따라 다르다.
            quiet: ``True`` 면 미검증 경고를 찍지 않는다.
            _sock: 테스트 이음새 -- 준비된(또는 가짜) 소켓을 주입한다.
        """
        if not isinstance(ip, str) or not ip.strip():
            raise DobotValueError(
                "MagicianE6(ip=...) 에 로봇 IP 를 주세요. 기본값을 두지 않는 이유는 "
                "Dobot 문서에 로봇 자신의 기본 IP 가 적혀 있지 않아서입니다 -- "
                "DobotStudio Pro 연결 화면에서 확인하세요."
            )
        self.ip = ip.strip()
        self.port = int(port)
        self.timeout = float(timeout)
        self.auto_clear_alarms = bool(auto_clear_alarms)
        self.z_floor = None if z_floor is None else float(z_floor)
        self._z_floor_warned = False
        self._speed = speed
        self._collision_level = collision_level
        self.tool_do_index = int(tool_do_index)
        self._sock = _sock
        self._owns_sock = _sock is None
        self._reported: set = set()

        # ★ 명령마다 잠금을 잡는다. 공식 래퍼도 sendRecvMsg 를 globalLock 으로
        # 감싼다 -- 안 잡으면 두 스레드의 send/recv 가 엇갈려 **한 쪽이 다른 쪽의
        # 응답을 받는다.** 교실에서 실제로 그럴 수 있다: 제스처 조종 루프와
        # 카메라 스레드가 같은 팔을 쓴다. RLock 인 이유는 _call 안에서 다시
        # _call 을 부르는 길(예: wait → robot_mode)이 있어서다.
        self._lock = threading.RLock()
        # ';' 종결자 뒤에 남은 바이트. 응답 두 개가 한 번에 오면 여기 보관해
        # 다음 읽기에 쓴다 -- 버리면 그 다음 명령이 남의 응답을 읽는다.
        self._rx = b""

        if not quiet:
            _say(
                "MagicianE6 는 아직 실물에서 검증되지 않았습니다(2026-12-10). "
                "좌표·바닥 하한·집게 핀이 실제와 다를 수 있으니 처음에는 속도를 낮추고 "
                "사람이 지켜보는 상태에서 쓰세요. 확인이 필요한 항목은 "
                "dobotkit.arm.magiciane6.UNVERIFIED 에 있습니다."
            )

        if auto_connect:
            self.connect()
            if auto_enable:
                self.enable()

    # -- lifecycle -----------------------------------------------------------

    def connect(self) -> None:
        """Open the dashboard socket and apply ``speed`` / ``collision_level``."""
        if self._sock is None:
            try:
                self._sock = socket.create_connection(
                    (self.ip, self.port), timeout=self.timeout
                )
            except OSError as e:
                raise DobotConnectionError(
                    f"E6 에 접속하지 못했습니다 ({self.ip}:{self.port}): {e}. "
                    "확인할 것 -- (1) PC 랜선이 로봇에 꽂혀 있는지, "
                    "(2) PC IP 가 로봇과 같은 대역인지 -- 기기마다 다르다(실측 사례 192.168.1.20), "
                    "(3) 로봇이 TCP/IP 제어 모드인지, "
                    "(4) DobotStudio Pro 가 그 포트를 쓰고 있지 않은지."
                ) from e
            self._sock.settimeout(self.timeout)
        if self._speed is not None:
            self.set_speed(self._speed)
        if self._collision_level is not None:
            self.set_collision_level(self._collision_level)

    def disconnect(self) -> None:
        """Stop motion and close the socket."""
        try:
            if self._sock is not None:
                try:
                    self._call("Stop()", check=False)
                except Exception:  # pragma: no cover - 끊는 길은 늘 열려 있어야 한다
                    pass
        finally:
            if self._sock is not None and self._owns_sock:
                try:
                    self._sock.close()
                finally:
                    self._sock = None

    def __enter__(self) -> "MagicianE6":
        if self._sock is None:
            self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.disconnect()
        return False   # 원래 예외를 삼키지 않는다

    # -- wire ----------------------------------------------------------------

    def _send(self, command: str) -> str:
        """Send one dashboard command and return exactly one reply string.

        응답은 ``ErrorID,{value},Command();`` 이고 **';' 로 끝난다**(프로토콜 문서
        확인). 요청 쪽은 종결자가 없다 -- "닫는 괄호로 끝난다" 가 규약이다.

        여기서 두 가지를 공식 래퍼보다 엄격하게 한다:

        1. **종결자까지 모은다.** 공식은 ``recv(1024)`` 한 번으로 끝내서 긴 응답을
           자른다.
        2. **종결자 뒤에 남은 바이트를 보관한다**(:attr:`_rx`). 응답 두 개가 한
           TCP 조각으로 합쳐 오면, 버리는 순간 **다음 명령이 남의 응답을 읽는다.**
        """
        if self._sock is None:
            raise DobotConnectionError("연결되지 않았습니다. connect() 를 먼저 부르세요.")
        with self._lock:
            self._sock.sendall(command.encode("utf-8"))
            while b";" not in self._rx:
                try:
                    part = self._sock.recv(_RECV_CHUNK)
                except socket.timeout as e:
                    # ★ 시간이 다 됐는데 **뭔가 와 있으면** 그것을 응답으로 쓴다.
                    # 종결자 없이 오는 답이 있다("Not Tcp" 가 그렇다) -- 그걸 기다리다
                    # 시간을 다 쓰고 버리면 원인을 영원히 알 수 없다.
                    if self._rx:
                        break
                    # 아무것도 못 받았으면 버퍼를 비우고 올린다. 비우지 않으면,
                    # 늦게 도착한 답이 남아서 **다음 명령이 그 답을 자기 것으로
                    # 읽는다**(한 번 어긋나면 영구히 어긋난다).
                    self._rx = b""
                    raise DobotConnectionError(
                        f"E6 가 {self.timeout}초 안에 '{command}' 에 답하지 않았습니다."
                    ) from e
                except OSError as e:
                    self._rx = b""
                    raise DobotConnectionError(f"E6 와의 통신이 끊겼습니다: {e}") from e
                if not part:
                    self._rx = b""
                    raise DobotConnectionError("E6 가 연결을 끊었습니다.")
                self._rx += part
            reply, sep, rest = self._rx.partition(b";")
            self._rx = rest if sep else b""
            return reply.decode("utf-8", errors="replace").strip()

    @staticmethod
    def _parse(reply: str) -> Tuple[int, str]:
        """``ErrorID,{value},Cmd(...)`` -> ``(error_id, value)``."""
        if "Not Tcp" in reply:
            raise DobotValueError(
                "로봇이 TCP/IP 제어 모드가 아닙니다. DobotStudio Pro 에서 TCP/IP "
                "모드로 바꾸거나, 아무도 쓰고 있지 않은 것을 확인한 뒤 "
                "request_control() 로 제어권을 요청하세요."
            )
        head, _, rest = reply.partition(",")
        try:
            err = int(head.strip())
        except ValueError:
            raise DobotConnectionError(
                f"E6 응답을 해석할 수 없습니다: {reply!r}"
            ) from None
        value = ""
        if rest.startswith("{"):
            end = rest.find("}")
            if end != -1:
                value = rest[1:end]
        return err, value

    def _call(self, command: str, *, check: bool = True) -> str:
        """Send a command, raise on a nonzero ErrorID, return the ``{...}`` payload.

        오류 코드(프로토콜 문서): ``-1`` 지금 상태에서 못 쓰는 명령,
        ``-10000`` 없는 명령, ``-20000`` 인자 개수 틀림,
        ``-3000n`` n번째 인자 형이 틀림, ``-4000n`` n번째 인자가 범위를 벗어남.
        """
        err, value = self._parse(self._send(command))
        if check and err != 0:
            raise DobotValueError(
                f"E6 가 '{command}' 를 거부했습니다 (ErrorID={err}). "
                "-1: 지금 상태에서 못 쓰는 명령(비활성 상태 등) · "
                "-10000: 없는 명령 · -20000: 인자 개수 틀림 · "
                "-3000n: n번째 인자 형이 틀림 · -4000n: n번째 인자가 범위 밖."
            )
        return value

    # -- state ---------------------------------------------------------------

    def robot_mode(self) -> int:
        """Return the controller's RobotMode (see :data:`MODE_NAMES`)."""
        value = self._call("RobotMode()")
        try:
            return int(float(value.split(",")[0]))
        except (ValueError, IndexError):
            raise DobotConnectionError(
                f"RobotMode 응답을 읽을 수 없습니다: {value!r}"
            ) from None

    def describe_mode(self) -> str:
        """사람이 읽는 현재 상태."""
        mode = self.robot_mode()
        return f"{MODE_NAMES.get(mode, '알 수 없음')}(RobotMode={mode})"

    def current_command_id(self) -> Optional[int]:
        """컨트롤러가 지금 실행 중인 큐 명령의 ID. 못 읽으면 ``None``.

        공식 예제(``DobotDemo.RunPoint``)가 완료 판정에 쓰는 값이다. 예제는 피드백
        포트(30004)의 구조체에서 읽지만, 같은 값을 대시보드
        ``GetCurrentCommandID()`` 로도 읽을 수 있어 소켓 하나로 끝낸다.
        """
        try:
            value = self._call("GetCurrentCommandID()")
            return int(float(value.split(",")[0]))
        except (DobotValueError, DobotConnectionError, ValueError, IndexError):
            return None

    def enable(self) -> None:
        """Clear errors, enable the arm, and wait until it reports idle.

        **왜 이게 중요한가** -- E6 는 ``EnableRobot()`` 전에 모션 명령을 받으면
        오류도 내지 않고 **그냥 안 움직인다.** 코드는 멀쩡하고 로봇은 가만히 있는
        상태가 되어 교실에서 원인을 찾을 수 없다. 그래서 기본으로 켠다.

        ``PowerOn()`` 은 부르지 않는다 -- 공식 예제도 부르지 않는다(E6 는 컨트롤
        박스가 내장이다). 전원이 꺼져 있으면 알려 준다.
        """
        self._call("ClearError()", check=False)
        self._call("EnableRobot()")
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            mode = self.robot_mode()
            if mode == MODE_ENABLE:
                return
            if mode == MODE_ERROR:
                raise DobotValueError(
                    "E6 가 오류 상태(RobotMode=9)입니다. 비상정지 버튼이 눌려 있는지, "
                    "충돌로 멈춰 있는지 확인하고 clear_alarms() 를 부르세요."
                )
            if mode == MODE_POWEROFF:
                raise DobotValueError(
                    "E6 가 전원 꺼짐 상태(RobotMode=3)입니다. 사람이 전원을 켠 뒤 "
                    "약 10초 기다리고 다시 시도하세요."
                )
            time.sleep(_POLL)
        _say(f"Enable 후 {self.timeout}초 안에 '활성·대기' 가 되지 않았습니다 "
             f"(지금 {self.describe_mode()}). 그대로 진행합니다.")

    def alarms(self) -> List[str]:
        """현재 오류를 사람이 읽는 줄로. Lite 의 :meth:`alarms` 와 같은 자리."""
        mode = self.robot_mode()
        out: List[str] = []
        if mode == MODE_COLLISION:
            out.append("충돌이 감지되어 멈췄습니다(RobotMode=11). 팔에 걸린 것을 "
                       "치우고 clear_alarms() 를 부르세요.")
        if mode == MODE_ERROR:
            got = self._call("GetErrorID()", check=False)
            # 프로토콜 문서: 첫 묶음이 컨트롤러·알고리즘 경보이고, 그 안의 -2 가
            # 충돌감지, -3 이 세이프스킨 충돌이다. 나머지 여섯 묶음은 서보별.
            extra = " (-2 는 충돌감지입니다)" if "-2" in got else ""
            out.append(f"컨트롤러 오류 상태입니다. GetErrorID={got}{extra}")
        return out

    def check_alarms(self) -> None:
        """오류가 있으면 예외를 던진다. Lite 와 같은 자리."""
        found = self.alarms()
        if found:
            raise DobotValueError("\n".join(found))

    def clear_alarms(self, *, settle: float = 0.3) -> bool:
        """Clear the controller's error state. 풀렸으면 ``True``.

        E6 는 ``ClearError()`` 하나다. 충돌로 멈춘 뒤에는 **다시 ``EnableRobot()``
        이 필요할 수 있다** -- 그래서 풀고 나서 상태를 보고 비활성이면 다시 켠다.

        ★ 재활성이 **실패하면 ``False``** 다. 예전에는 '오류/충돌이 아니면 성공'
        으로 봐서, 재활성이 거부돼 비활성으로 남아도 ``True`` 를 돌려줬다 --
        그러면 호출자가 "풀렸다" 고 믿고 모션을 보내고, 팔은 조용히 안 움직인다.
        """
        self._call("ClearError()", check=False)
        time.sleep(settle)
        mode = self.robot_mode()
        if mode in (MODE_DISABLED, MODE_POWEROFF):
            try:
                self._call("EnableRobot()")
            except (DobotValueError, DobotConnectionError) as e:
                self._report_once(mode, f"경보를 지운 뒤 다시 켜지 못했습니다: {e}")
                return False
            time.sleep(settle)
            mode = self.robot_mode()
        ok = mode == MODE_ENABLE or mode in (MODE_RUNNING, MODE_SINGLE_MOVE)
        if not ok:
            self._report_once(
                mode,
                f"오류가 소프트웨어로 풀리지 않습니다 ({MODE_NAMES.get(mode, mode)}). "
                "비상정지 버튼이 눌려 있거나 사람이 치워야 하는 상태입니다.",
            )
        return ok

    def _report_once(self, key: Any, text: str) -> None:
        """같은 원인은 한 번만 알린다 -- 제스처 루프가 출력창을 덮지 않게."""
        if key not in self._reported:
            self._reported.add(key)
            _say(text)

    def _auto_clear(self) -> None:
        if not self.auto_clear_alarms:
            return
        mode = self.robot_mode()
        if mode in _BAD_MODES:
            _say(f"{MODE_NAMES.get(mode, mode)} 상태라 해제하고 계속합니다.")
            self.clear_alarms()

    def get_pose(self) -> dict:
        """Return the current Cartesian pose as a dict.

        E6 는 6축이라 ``{x, y, z, rx, ry, rz}`` 를 돌려준다. ``r`` 키도 함께 넣어
        Lite 코드(``pose["r"]``)가 그대로 돌아가게 한다 -- ``r`` 은 ``rz`` 다.
        """
        x, y, z, rx, ry, rz = self._floats(self._call("GetPose()"), 6, "GetPose")
        return {"x": x, "y": y, "z": z, "rx": rx, "ry": ry, "rz": rz, "r": rz}

    def get_angle(self) -> dict:
        """Return the current joint angles as ``{j1..j6}`` in degrees."""
        nums = self._floats(self._call("GetAngle()"), 6, "GetAngle")
        return {f"j{i + 1}": v for i, v in enumerate(nums)}

    def positive_kin(self, j1: float, j2: float, j3: float, j4: float,
                     j5: float, j6: float) -> Optional[dict]:
        """Forward kinematics **on the controller**: joint angles -> Cartesian pose.

        ★ 이것이 관절 이동의 바닥 구멍을 막아 준다. 공식 규격(V4.6.6, 2.3절)의
        ``PositiveKin(J1,J2,J3,J4,J5,J6,user,tool)`` 이고 ``ErrorID,{x,y,z,a,b,c}``
        를 돌려준다 -- 즉 **움직이기 전에** 그 관절 자세의 공구 높이를 알 수 있다.
        링크 상수를 우리가 몰라도 컨트롤러가 계산해 준다.

        컨트롤러가 이 명령을 거부하거나 응답을 못 읽으면 ``None`` 을 돌려준다
        (그때는 호출자가 사후 확인으로 물러선다).
        """
        angles = ",".join(f"{float(v):f}" for v in (j1, j2, j3, j4, j5, j6))
        try:
            x, y, z, a, b, c = self._floats(
                self._call(f"PositiveKin({angles})"), 6, "PositiveKin"
            )
        except (DobotValueError, DobotConnectionError):
            return None
        return {"x": x, "y": y, "z": z, "rx": a, "ry": b, "rz": c, "r": c}

    @staticmethod
    def _floats(value: str, count: int, what: str) -> List[float]:
        parts = [p for p in value.replace(" ", "").split(",") if p]
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            raise DobotConnectionError(
                f"{what} 응답에 숫자가 아닌 값이 있습니다: {value!r}"
            ) from None
        if len(nums) < count:
            raise DobotConnectionError(
                f"{what} 가 {count}개를 돌려줘야 하는데 {len(nums)}개입니다: {value!r}"
            )
        return nums[:count]

    # -- speed / safety ------------------------------------------------------

    def set_speed(
        self, percent: Optional[float] = None, acceleration: Optional[float] = None
    ) -> None:
        """Set the global speed ratio (and optionally acceleration), both in percent.

        ``SpeedFactor`` 는 **1~100 정수**다(프로토콜 문서). Lite 와 인자 이름을
        맞췄다. 실제 속도 = 소프트웨어 설정 속도 x 전역비 x 명령별 비율.
        """
        if percent is not None:
            p = self._percent(percent, "속도")
            self._call(f"SpeedFactor({p})")
            self._speed = p
        if acceleration is not None:
            a = self._percent(acceleration, "가속도")
            self._call(f"AccJ({a})")
            self._call(f"AccL({a})")

    @staticmethod
    def _percent(value: float, what: str) -> int:
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise DobotValueError(f"{what}는 숫자여야 합니다 (받은 값 {value!r}).") from None
        if not math.isfinite(v):
            raise DobotValueError(f"{what}에 숫자가 아닌 값이 왔습니다 ({value!r}).")
        p = int(round(v))
        if not 1 <= p <= 100:
            raise DobotValueError(f"{what}는 1~100 사이여야 합니다 (받은 값 {value}).")
        return p

    def get_speed(self) -> dict:
        """현재 전역 속도비. E6 에는 되읽는 대시보드 명령이 없어 보낸 값을 돌려준다."""
        return {"percent": self._speed}

    def set_collision_level(self, level: int) -> None:
        """Set collision-detection sensitivity: 0 = off, 1~5 = sensitivity.

        ★ **E6 의 진짜 하드웨어 보호장치다.** 바닥 하한은 라이브러리가 계산해서
        막는 것이라 관절 이동을 못 막지만, 충돌감지는 컨트롤러가 직접 한다.
        바닥 하한이 실측되기 전까지는 켜 두는 것을 권한다.

        0 으로 끄지 마라 -- 책상을 밀 때 유일하게 남는 보호가 사라진다.
        """
        try:
            lv = int(level)
        except (TypeError, ValueError):
            raise DobotValueError(f"충돌감지 단계는 0~5 정수입니다 (받은 값 {level!r}).") from None
        if not 0 <= lv <= 5:
            raise DobotValueError(f"충돌감지 단계는 0~5 입니다 (받은 값 {level}).")
        if lv == 0:
            _say("충돌감지를 **끕니다**(0). E6 에서 팔이 책상을 밀 때 남는 보호가 "
                 "없어집니다 -- 꼭 필요한 경우에만 쓰세요.")
        self._call(f"SetCollisionLevel({lv})")
        self._collision_level = lv

    def request_control(self) -> None:
        """Ask the controller for TCP/IP control (V4.6.0+ ``RequestControl()``).

        응답에 ``Not Tcp`` 가 오면 로봇이 TCP/IP 제어 모드가 아니라는 뜻이다. 보통은
        DobotStudio Pro 에서 바꾸지만, 이 명령으로 **프로그램에서 요청**할 수도 있다
        (규격상 전원이 꺼져 있거나 비활성일 때만 허용된다).

        ⚠️ **자동으로 부르지 않는다.** 로봇의 제어권을 가져오는 일은 다른 사람이
        쓰는 중일 수 있어, 조용히 하면 안 된다. 사람이 뜻을 갖고 부를 때만 보낸다.
        """
        self._call("RequestControl()")

    def set_safe_wall(self, index: int, on: bool) -> None:
        """Enable/disable a **safety wall** already defined in DobotStudio Pro.

        ★ 2026-12-10 규격 재조사에서 찾은 것. ``SetSafeWallEnable(index,value)``,
        index 범위 [1,8]. **컨트롤러가 직접 막는 평면**이라 관절 이동에도 통한다 --
        라이브러리의 바닥 하한보다 강한 보호다.

        ⚠️ 단, **벽의 위치는 TCP 로 정할 수 없다.** 규격이 "needs to be added in the
        software first" 라고 못 박았다. 즉 책상 높이에 벽을 하나 그려 두는 일은
        DobotStudio Pro 에서 사람이 미리 해야 하고, 이 메서드는 그것을 켜고 끌 뿐이다.
        그래서 라이브러리의 z 하한은 **그대로 필요하다.**
        """
        self._call(f"SetSafeWallEnable({self._index(index, 8, '안전벽')},{1 if on else 0})")

    def set_work_zone(self, index: int, on: bool) -> None:
        """Enable/disable a **safety zone** already defined in DobotStudio Pro.

        ``SetWorkZoneEnable(index,value)``, index 범위 [1,6]. :meth:`set_safe_wall`
        과 같은 조건 -- 영역 자체는 DobotStudio Pro 에서 미리 그려 둬야 한다.
        """
        self._call(f"SetWorkZoneEnable({self._index(index, 6, '안전영역')},{1 if on else 0})")

    @staticmethod
    def _index(value: Any, high: int, what: str) -> int:
        try:
            i = int(value)
        except (TypeError, ValueError):
            raise DobotValueError(f"{what} 번호는 1~{high} 정수입니다 (받은 값 {value!r}).") from None
        if not 1 <= i <= high:
            raise DobotValueError(f"{what} 번호는 1~{high} 입니다 (받은 값 {value}).")
        return i

    # -- z floor -------------------------------------------------------------

    def _clamp_z(self, z: float, what: str = "이동") -> float:
        """바닥 하한보다 낮은 z 를 하한으로 **잘라낸다**. 예외는 던지지 않는다.

        Lite 와 같은 이유로 잘라낸다 -- 제스처 조종이 ``move_relative(0, 0, -15)`` 를
        손짓마다 부르므로 예외를 던지면 수업이 멈춘다. 경고는 **처음 한 번만** 낸다.

        ⚠️ E6 의 하한은 **아직 측정값이 아니다**(:data:`Z_FLOOR_UNMEASURED`).
        """
        floor = self.z_floor
        if floor is None or not math.isfinite(z) or z >= floor:
            return z
        if not self._z_floor_warned:
            self._z_floor_warned = True
            _say("%s: z=%.1f 는 바닥(%.1f)보다 낮아서 바닥에서 멈춥니다. "
                 "더 내려가면 팔이 책상을 밉니다. 이 하한은 국립부산과학관 설치기에서 "
                 "실측한 값이라, 다른 자리에 설치했으면 다시 재서 "
                 "MagicianE6(z_floor=...) 로 주세요."
                 % (what, z, floor))
        return floor

    # -- motion --------------------------------------------------------------

    def wait(self, timeout: float = 30.0, *, command_id: Optional[int] = None) -> bool:
        """Block until motion finishes. 끝났으면 ``True``.

        **공식 예제(``DobotDemo.RunPoint``)와 같은 판정**이다: 상태가 5(활성·대기)
        이고 **실행 중인 큐 ID 가 기다리는 명령에 도달**했을 때 끝난 것으로 본다.

        왜 상태만 보면 안 되는가 -- 모션 명령은 큐에 들어가므로, 보낸 직후에는
        아직 5(대기)다. 상태만 보면 **움직이기도 전에 "끝났다"** 고 답한다.
        큐 ID 를 같이 보면 그 창이 사라진다.

        ``command_id`` 가 ``None`` 이거나 컨트롤러가 ID 를 안 주면 상태만 보고
        판정하되, 그 한계를 한 번 알린다.

        오류·충돌로 멈춘 경우는 "끝남" 이 아니라 **``False``** 다 -- 호출자가
        계속 진행하면 안 되는 상태다.
        """
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            mode = self.robot_mode()
            if mode in _BAD_MODES:
                _say(f"이동 중 {MODE_NAMES.get(mode, mode)} 상태가 되어 멈췄습니다.")
                return False
            if mode == MODE_ENABLE:
                if command_id is None:
                    return True
                current = self.current_command_id()
                if current is None:
                    self._report_once(
                        "no-cmd-id",
                        "컨트롤러가 큐 ID 를 돌려주지 않아 상태만 보고 이동 완료를 "
                        "판정합니다 -- 다음 줄이 조금 일찍 실행될 수 있습니다.",
                    )
                    return True
                # '>=' 인 이유: 큐가 그 명령을 지나쳐 버리면 '==' 는 영원히 안 맞는다.
                if current >= command_id:
                    return True
            time.sleep(_POLL)
        _say(f"{timeout:.0f}초 안에 이동이 끝나지 않았습니다 "
             f"(지금 {MODE_NAMES.get(self.robot_mode(), '?')}). 다음 줄로 넘어갑니다.")
        return False

    def _move(self, command: str, *, wait: bool) -> Optional[int]:
        """Send a motion command, optionally block, return its queue ID."""
        value = self._call(command)
        try:
            cmd_id: Optional[int] = int(float(value.split(",")[0]))
        except (ValueError, IndexError):
            cmd_id = None
        if wait:
            self.wait(command_id=cmd_id)
        return cmd_id

    def move_to(
        self, x: float, y: float, z: float, r: float = 0, *,
        rx: Optional[float] = None, ry: Optional[float] = None, wait: bool = True,
    ) -> Optional[int]:
        """Move to an absolute Cartesian pose in a straight line. 기본으로 기다린다.

        ``(x, y, z, r)`` 는 Lite 와 **같은 뜻**이다 -- ``r`` 은 공구의 회전이고 E6 의
        ``Rz`` 에 해당한다. 나머지 두 자세각은 '공구가 아래를 본다' 고 보는
        :data:`TOOL_DOWN_RX` / :data:`TOOL_DOWN_RY` 를 쓴다. 다른 자세가 필요하면
        ``rx=`` / ``ry=`` 로 직접 준다.

        Lite 의 ``mode=`` 인자는 없다 -- E6 는 항상 직선(``MovL``)이다.

        ⚠️ 공구가 아래를 보는 자세가 (180, 0) 이라는 것은 **아직 미검증**이다.
        """
        self._auto_clear()
        z = self._clamp_z(z, "move_to")
        pose = (x, y, z,
                TOOL_DOWN_RX if rx is None else rx,
                TOOL_DOWN_RY if ry is None else ry,
                r)
        # ★ V4 와이어 형식: MovL(pose={x,y,z,rx,ry,rz}) -- 위치 인자 + 좌표모드가 아니다.
        return self._move(f"MovL(pose={_fmt6(pose)})", wait=wait)

    def move_relative(
        self, dx: float = 0, dy: float = 0, dz: float = 0, dr: float = 0,
        *, wait: bool = True,
    ) -> Optional[int]:
        """Move by a relative Cartesian offset. 기본으로 기다린다.

        ★ 내려가는 이동(``dz < 0``)일 때만 지금 높이를 읽어 **바닥 하한**에 맞춰
        ``dz`` 를 줄인다. Lite 와 똑같은 이유다 -- 제스처 조종이 이 함수를 손짓마다
        반복하므로, 하한이 없으면 z 가 끝없이 내려가 팔이 책상을 민다. 올라가는
        이동은 읽지 않는다(제스처 반응이 느려지지 않게).

        높이를 **읽지 못하면 내려가지 않는다** -- 예외를 던지지 않고(수업이 멈추므로)
        수평 성분만 보낸다. 모르는 상태로 내려가는 것이 가장 위험하다.
        """
        self._auto_clear()
        if dz < 0 and self.z_floor is not None:
            try:
                here = self.get_pose()
                allowed = self._clamp_z(here["z"] + dz, "move_relative") - here["z"]
                dz = min(0.0, allowed)
            except (DobotConnectionError, DobotValueError, KeyError) as e:
                self._report_once(
                    "pose-read-failed",
                    f"지금 높이를 읽지 못해(({e})) 내려가는 이동을 건너뜁니다 -- "
                    "바닥을 모르는 상태로 내려가면 팔이 책상을 밉니다.",
                )
                dz = 0.0
            if dz == 0.0 and dx == 0 and dy == 0 and dr == 0:
                return None   # 내려갈 수 없고 수평 성분도 없다
        # ★ 상대이동은 위치 인자다(pose={} 가 아니다) -- 공식 소스 확인.
        return self._move(
            f"RelMovLUser({_fmt6((dx, dy, dz, 0.0, 0.0, dr))[1:-1]})", wait=wait
        )

    def move_joints(
        self, j1: float, j2: float, j3: float, j4: float, j5: float, j6: float,
        *, wait: bool = True, check_floor: bool = True,
    ) -> Optional[int]:
        """Move in joint space (degrees). 6축에만 있어 Lite 에는 없는 메서드다.

        관절 한계(:data:`JOINT_LIMITS`)를 **보내기 전에** 막는다 -- 컨트롤러가
        거부하면 왜 거부했는지 학생에게 보이지 않기 때문이다.

        ★ **바닥 하한도 보내기 전에 막는다** (2026-12-10 공식 규격 재조사로 가능해졌다).
        컨트롤러의 순기구학 ``PositiveKin`` 으로 **그 관절 자세의 공구 높이를 미리
        계산**해, 바닥보다 낮으면 **보내지 않고 예외를 던진다.** 여기서 예외를 던지는
        것이 맞다 -- 관절 각도는 잘라낼 수가 없고(어느 축을 얼마나 줄일지 정답이 없다),
        제스처 조종은 이 메서드를 쓰지 않으므로 수업이 멈출 위험이 없다.

        ``PositiveKin`` 을 못 쓰는 컨트롤러라면 **이동한 뒤 높이를 확인해 경고**하는
        쪽으로 물러선다(그때는 미리 막지 못한다).

        수업 코드에서는 여전히 :meth:`move_to` 를 쓰는 것이 낫다. 쓸 때는
        :meth:`set_collision_level` 을 켜 두라 -- 그게 컨트롤러가 직접 하는 보호다.
        """
        angles = []
        for idx, (value, limit) in enumerate(
            zip((j1, j2, j3, j4, j5, j6), JOINT_LIMITS), start=1
        ):
            try:
                v = float(value)
            except (TypeError, ValueError):
                raise DobotValueError(
                    f"J{idx} 에 숫자가 아닌 값이 왔습니다 ({value!r})."
                ) from None
            # ★ math.isfinite 가 먼저다 -- NaN 은 `abs(nan) > limit` 가 False 라
            # 한계 검사를 **그냥 통과해** 컨트롤러까지 간다.
            if not math.isfinite(v):
                raise DobotValueError(f"J{idx} 에 숫자가 아닌 값이 왔습니다 ({value!r}).")
            if abs(v) > limit:
                raise DobotValueError(
                    f"J{idx}={v}도 는 이 팔의 한계 ±{limit}도 를 넘습니다."
                )
            angles.append(v)

        # ★ 보내기 전에 바닥을 막는다 -- 컨트롤러 순기구학으로 미리 계산한다.
        preflight = None
        if check_floor and self.z_floor is not None:
            preflight = self.positive_kin(*angles)
            if preflight is not None and preflight["z"] < self.z_floor:
                raise DobotValueError(
                    "이 관절 자세는 공구를 바닥(%.1f)보다 낮은 z=%.1f 로 내립니다 -- "
                    "보내지 않았습니다. 그대로 가면 팔이 책상을 밀고 본체가 들립니다. "
                    "직교 좌표로 움직이세요(move_to). 책상이 아닌 곳에 세웠다면 "
                    "MagicianE6(z_floor=...) 를 맞춰 주세요."
                    % (self.z_floor, preflight["z"])
                )

        self._auto_clear()
        # ★ V4 와이어 형식: MovJ(joint={j1,...,j6})
        cmd_id = self._move(f"MovJ(joint={_fmt6(angles)})", wait=wait)
        # 순기구학을 못 썼을 때만 사후 확인으로 물러선다(미리 막지 못한 경우).
        if check_floor and wait and self.z_floor is not None and preflight is None:
            self._warn_if_below_floor()
        return cmd_id

    def _warn_if_below_floor(self) -> None:
        """관절 이동 뒤 공구가 바닥보다 낮아졌으면 알린다(미리 막을 수는 없다)."""
        try:
            z = self.get_pose()["z"]
        except (DobotConnectionError, DobotValueError, KeyError):
            return
        if self.z_floor is not None and z < self.z_floor:
            _say("⚠️ 관절 이동으로 공구가 바닥(%.1f)보다 낮은 z=%.1f 에 있습니다. "
                 "팔이 책상을 밀고 있을 수 있습니다 -- 바로 올리세요. "
                 "관절 이동은 바닥 하한을 미리 막지 못합니다."
                 % (self.z_floor, z))

    def home(
        self, x: Optional[float] = None, y: Optional[float] = None,
        z: Optional[float] = None, r: Optional[float] = None, *, wait: bool = True,
    ) -> Optional[int]:
        """Return to the home pose. Lite 와 인자는 맞췄지만 **동작이 다르다.**

        * 좌표를 **하나도 주지 않으면** 모든 관절 0도 자세로 간다. E6 에는 Lite 의
          ``SetHOMEParams`` 같은 '저장된 홈' 이 대시보드 명령에 없어서, 기기와
          무관하게 재현되는 관절 0도 를 홈으로 삼는다.
        * 좌표를 주면 **그 자리로 이동만** 한다(저장된 홈을 바꾸지 않는다 -- 바꿀
          명령이 없다). 일부만 주면 나머지 축은 지금 값을 그대로 쓴다.
          **자세각(rx, ry)도 지금 값을 유지한다** -- 예전에는 공구를 아래로
          향하게 덮어써서, ``home(z=80)`` 한 번에 손목 자세가 조용히 바뀌었다.

        차이는 :data:`LITE_DIFFERENCES` 에도 적어 뒀다.
        """
        if x is None and y is None and z is None and r is None:
            return self.move_joints(0, 0, 0, 0, 0, 0, wait=wait)
        here = self.get_pose()
        return self.move_to(
            here["x"] if x is None else x,
            here["y"] if y is None else y,
            here["z"] if z is None else z,
            here["r"] if r is None else r,
            rx=here["rx"], ry=here["ry"],     # 자세각은 건드리지 않는다
            wait=wait,
        )

    # -- end effector --------------------------------------------------------

    def grip(self, on: bool, *, wait: bool = True, settle: float = EFFECTOR_SETTLE) -> None:
        """집게 닫기(잡기, ``on=True``) / 열기(놓기). **기본으로 기다린다.**

        공식 소스에 집게 전용 명령이 없어서 **공구단 디지털 출력**으로 제어한다
        (``ToolDOInstant`` -- 큐를 거치지 않는 즉시 명령). 핀 번호는
        ``MagicianE6(tool_do_index=...)`` 로 준다.
        ⚠️ 어느 핀이 집게인지는 배선에 달렸다 -- 미검증 항목이다.
        """
        self._call(f"ToolDOInstant({self.tool_do_index},{1 if on else 0})")
        if wait:
            time.sleep(settle)

    def suck(self, on: bool, *, wait: bool = True, settle: float = EFFECTOR_SETTLE) -> None:
        """흡착 켜기/끄기. E6 에서는 :meth:`grip` 과 같은 디지털 출력을 쓴다.

        Lite 수업 코드가 ``suck`` 을 부르므로 이름을 맞춰 둔다 -- 실제로 무엇이
        달렸는지는 배선이 정한다. E6 에는 에어펌프가 없어 ``pump_off`` 도 없다.
        """
        self.grip(on, wait=wait, settle=settle)

    def digital_out(self, index: int, on: bool, *, instant: bool = True) -> None:
        """베이스 디지털 출력 하나를 켜고 끈다 (E6 는 DI/DO 가 16개씩 있다).

        ``instant=True``(기본)는 즉시 실행, ``False`` 는 큐에 넣어 모션과 순서를
        맞춘다(프로토콜 문서의 queue/immediate 구분).
        """
        cmd = "DOInstant" if instant else "DO"
        self._call(f"{cmd}({int(index)},{1 if on else 0})")

    def digital_in(self, index: int) -> int:
        """베이스 디지털 입력 하나를 읽는다."""
        return int(float(self._call(f"DI({int(index)})") or 0))

    # -- compound ------------------------------------------------------------

    def pick_and_place(
        self, src: Point, dst: Point, z_safe: float, settle_ms: int = 200
    ) -> None:
        """Pick an object at ``src`` and place it at ``dst``.

        Lite 와 **똑같은 8단계**다: 집는 곳 위로 이동 -> 내려가기 -> 잡기 -> 올리기 ->
        놓는 곳 위로 -> 내려가기 -> 놓기 -> 올리기. 세 z 값 모두 바닥 하한에 걸린다.
        """
        self._auto_clear()
        sx, sy, sz = src
        dx, dy, dz = dst
        sz = self._clamp_z(sz, "pick_and_place 집는 높이")
        dz = self._clamp_z(dz, "pick_and_place 놓는 높이")
        z_safe = self._clamp_z(z_safe, "pick_and_place 이동 높이")
        settle = max(0.0, settle_ms / 1000.0)
        self.move_to(sx, sy, z_safe)
        self.move_to(sx, sy, sz)
        self.grip(True, settle=settle)
        self.move_to(sx, sy, z_safe)
        self.move_to(dx, dy, z_safe)
        self.move_to(dx, dy, dz)
        self.grip(False, settle=settle)
        self.move_to(dx, dy, z_safe)

    # -- reporting -----------------------------------------------------------

    def report(self) -> str:
        """사람이 읽는 현재 상태 한 뭉치. Lite 의 :meth:`frame_report` 자리."""
        mode = self.describe_mode()
        pose = self.get_pose()
        ang = self.get_angle()
        lines = [
            f"Magician E6 @ {self.ip}:{self.port}",
            f"  상태     {mode}",
            "  자세     " + "  ".join(
                f"{k}={pose[k]:.2f}" for k in ("x", "y", "z", "rx", "ry", "rz")
            ),
            "  관절     " + "  ".join(f"{k}={ang[k]:.2f}" for k in sorted(ang)),
            f"  바닥하한 {self.z_floor}  (⚠️ 실측 아님)",
            f"  충돌감지 {self._collision_level if self._collision_level is not None else '건드리지 않음'}",
        ]
        for a in self.alarms():
            lines.append(f"  ⚠️ {a}")
        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"MagicianE6(ip={self.ip!r}, port={self.port})"
