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
* **Queued motion.** Motion commands are always queued on-device;
  ``connect()`` clears and starts the queue so anything sent afterwards
  actually executes. ``wait=True`` sends ``isWaitForFinish=true`` (matching
  DobotLab) so DobotLink itself blocks until the move physically completes --
  there is no client-side polling.
* **Safe teardown.** Used as a context manager, ``__exit__`` always stops
  the queue and disconnects -- even if the ``with`` body raised -- and
  never suppresses the original exception.
* **``port="auto"``.** Resolves to the first port DobotLink's
  ``SearchDobot`` reports, at :meth:`connect` time.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

from dobotkit.arm.commands import ArmCommands
from dobotkit.arm.groups import EffectorGroup, IOGroup, SensorGroup
from dobotkit.enums import PTPMode
from dobotkit.exceptions import DobotConnectionError

__all__ = ["MagicianLite"]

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

    # -- pose / speed ------------------------------------------------------

    def get_pose(self) -> Any:
        """Read the current Cartesian + joint pose."""
        return self.cmds.get_pose()

    def set_speed(self, velocity: float, acceleration: float) -> None:
        """Set the PTP velocity / acceleration for Cartesian moves."""
        self.cmds.set_ptp_common_params(velocity, acceleration)
        self.cmds.set_ptp_coordinate_params(velocity, acceleration)

    # -- homing --------------------------------------------------------------

    def home(
        self, x: float = 200, y: float = 0, z: float = 0, r: float = 0, *, wait: bool = True
    ) -> Optional[int]:
        """Run the homing routine, targeting the given pose.

        When ``wait`` is True (default), ``isWaitForFinish=true`` is sent so
        DobotLink itself blocks until homing physically completes.
        """
        self.cmds.set_home_params(x, y, z, r, queued=True)
        return self.cmds.set_home_cmd(queued=True, wait_finish=wait)

    # -- moves -----------------------------------------------------------------

    def move_to(
        self, x: float, y: float, z: float, r: float = 0, *,
        mode: int = PTPMode.MOVL_XYZ, wait: bool = False,
    ) -> Optional[int]:
        """Move to an absolute Cartesian pose (defaults to a straight-line move).

        When ``wait`` is True, ``isWaitForFinish=true`` is sent so DobotLink
        itself blocks until the move physically completes; when False
        (default), the move is only queued and this returns immediately.
        """
        return self.cmds.set_ptp_cmd(mode, x, y, z, r, queued=True, wait_finish=wait)

    def move_relative(
        self, dx: float = 0, dy: float = 0, dz: float = 0, dr: float = 0, *, wait: bool = False
    ) -> Optional[int]:
        """Move by a relative Cartesian offset (straight-line increment)."""
        return self.cmds.set_ptp_cmd(
            PTPMode.MOVL_XYZ_INC, dx, dy, dz, dr, queued=True, wait_finish=wait
        )

    # -- effector aliases --------------------------------------------------

    def suck(self, on: bool, *, wait: bool = False) -> Optional[int]:
        """Turn the suction cup on (grab) or off (release).

        ``wait=True`` 면 이 동작이 실제로 끝날 때까지 기다린다(기본은 큐에만 넣는다).
        """
        idx = self.effector.suck(bool(on))
        if wait:
            self.wait()
        return idx

    def grip(self, on: bool, *, wait: bool = False) -> Optional[int]:
        """Close the gripper (``on=True``) or open it.

        ``wait=True`` 면 집게가 실제로 다 움직일 때까지 기다린다.
        """
        idx = self.effector.grip(bool(on))
        if wait:
            self.wait()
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
        sx, sy, sz = src
        dx, dy, dz = dst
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
    return ports[0]["portName"]
