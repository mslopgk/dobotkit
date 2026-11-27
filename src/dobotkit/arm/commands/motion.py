"""Motion command RPC wrappers (PTP, CP, ARC, jog, ...)."""
from __future__ import annotations
from typing import Any, Optional
from dobotkit.arm.commands._base import _Base


# isWaitForFinish 일 때 DobotLink 에 넘기는 동작 제한시간(ms). 안 주면 DobotLink 가 약 5초 뒤
# 'action timeout'(code 160) 을 내고 팔을 그 자리에 멈춘다(2026-11-24 실측). 느린 속도·긴 이동도
# 넉넉히 덮도록 2분. 소켓 대기(call_timeout)는 이보다 조금 길게 잡는다.
WAIT_ACTION_TIMEOUT_MS = 120_000
_WAIT_CALL_TIMEOUT = WAIT_ACTION_TIMEOUT_MS / 1000 + 5


class MotionMixin(_Base):
    """RPC wrappers for Magician arm motion commands (PTP, CP, ARC, jog, params)."""

    # -- pose / motion --
    def get_pose(self) -> Any:
        """Get current arm pose (x, y, z, r, jointAngle)."""
        return self._call("GetPose")

    def set_ptp_cmd(self, mode: int, x: float, y: float, z: float, r: float,
                    queued: bool = True, wait_finish: bool = False) -> int:
        """Send PTP (point-to-point) motion command; returns queued command index.

        When ``wait_finish`` is True, ``isWaitForFinish=true`` is sent so
        DobotLink blocks until the arm physically completes the move (matching
        DobotLab's own behaviour), and the call is given a longer timeout since
        a move can take several seconds.
        """
        extra = {"timeout": WAIT_ACTION_TIMEOUT_MS} if wait_finish else {}
        return self._queued_index(self._call(
            "SetPTPCmd", call_timeout=_WAIT_CALL_TIMEOUT if wait_finish else None,
            ptpMode=int(mode), x=float(x), y=float(y), z=float(z), r=float(r),
            isQueued=queued, isWaitForFinish=wait_finish, **extra))

    def set_home_params(self, x: float, y: float, z: float, r: float,
                        queued: bool = True) -> Any:
        """Set home position parameters."""
        return self._call("SetHOMEParams", x=x, y=y, z=z, r=r, isQueued=queued)

    def set_home_cmd(self, queued: bool = True, wait_finish: bool = False) -> int:
        """Send home command; returns queued command index.

        When ``wait_finish`` is True, ``isWaitForFinish=true`` is sent so
        DobotLink blocks until homing physically completes; homing is slow
        (~15-20s), so a longer timeout is used.
        """
        extra = {"timeout": WAIT_ACTION_TIMEOUT_MS} if wait_finish else {}
        return self._queued_index(self._call(
            "SetHOMECmd", call_timeout=_WAIT_CALL_TIMEOUT if wait_finish else None,
            isQueued=queued, isWaitForFinish=wait_finish, **extra))

    def set_ptp_common_params(self, velocity: float, acceleration: float) -> Any:
        """Set PTP common parameters (velocity and acceleration ratios)."""
        return self._call("SetPTPCommonParams",
                          velocityRatio=velocity, accelerationRatio=acceleration)

    def set_ptp_coordinate_params(self, velocity: float, acceleration: float, *,
                                  r_velocity: Optional[float] = None,
                                  r_acceleration: Optional[float] = None) -> Any:
        """Set PTP coordinate parameters (absolute mm/s, mm/s^2 for xyz and r)."""
        return self._call("SetPTPCoordinateParams",
                          xyzVelocity=velocity,
                          rVelocity=velocity if r_velocity is None else r_velocity,
                          xyzAcceleration=acceleration,
                          rAcceleration=acceleration if r_acceleration is None else r_acceleration)

    def set_ptp_joint_params(self, velocity: list, acceleration: list) -> Any:
        """Set PTP joint parameters (per-joint velocity / acceleration, 4 axes)."""
        return self._call("SetPTPJointParams", velocity=[float(v) for v in velocity],
                          acceleration=[float(a) for a in acceleration])

    def set_arm_speed_ratio(self, value: float, type: int = 1) -> Any:
        """``SetArmSpeedRatio`` — type 1 = DobotLab '속도 %' 블록(PTP 전체 비율에 곱해짐)."""
        return self._call("SetArmSpeedRatio", type=int(type), value=float(value))

    def get_ptp_common_params(self) -> Any:
        return self._call("GetPTPCommonParams")

    def get_ptp_coordinate_params(self) -> Any:
        return self._call("GetPTPCoordinateParams")

    def get_arm_speed_ratio(self, type: int = 1) -> Any:
        return self._call("GetArmSpeedRatio", type=int(type))

    def set_wait_cmd(self, ms: int, queued: bool = True) -> int:
        """Send wait command with timeout in milliseconds; returns queued command index."""
        return self._queued_index(self._call("SetWAITCmd", timeout=int(ms), isQueued=queued))
