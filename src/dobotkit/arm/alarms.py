"""Magician Lite 경보(알람) 코드표와 해석.

``GetAlarmsState`` 는 ``{"state": [바이트, ...]}`` 형태의 **비트맵**을 돌려준다.
비트 ``n``(= ``state[n // 8]`` 의 ``n % 8`` 번째 비트)이 켜져 있으면 **코드 n 경보**가
걸린 것이다. 예: 현장에서 보던 ``state[12] == 0x08`` 은 비트 99 = **과열 경보**.

코드표·문구·대처 분류의 근거는 DobotLab(Dobot 공식 블록코딩 앱)의 내부 알람 표다.
DobotLab 은 코드마다 대처를 세 가지로 나눈다 — 그대로 옮겼다:

* ``"clear"``   (DobotLab type 1) — 그냥 해제하면 된다.
* ``"move"``    (DobotLab type 0) — 축 한계·스텝 손실. 팔을 **작업 범위 안쪽(올바른 자리)으로
  옮긴 뒤** 해제해야 한다. 한계에 걸린 채로 해제하면 곧바로 다시 걸린다.
* ``"restart"`` (DobotLab type 2) — 과열·파일시스템 등. 소프트웨어로는 안 풀린다,
  **팔 전원을 껐다 켜야** 한다(과열이면 식힌 뒤).

모든 경보가 모션을 막지는 않는다(실측 2026-11-24: 경보 34 상태에서도 큐 명령은 실행됨).
모션을 조용히 막는 것은 과열(99) 같은 재시작 경보다 — "팔이 갑자기 안 움직여요"의
첫 점검이 이 표다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

__all__ = ["Alarm", "ALARM_TABLE", "decode_alarms"]

# code -> (한국어 설명, 대처). 문구는 DobotLab 한국어판을 다듬어 옮김.
ALARM_TABLE: Dict[int, Tuple[str, str]] = {
    1: ("포트 매개변수 오류(1, 2, 4, 5 중 하나여야 함)", "clear"),
    16: ("역기구학 계산 이상(갈 수 없는 좌표)", "clear"),
    17: ("역기구학 계산 오류(갈 수 없는 좌표)", "clear"),
    18: ("목표 좌표의 관절 각도가 소프트 한계를 넘음", "clear"),
    19: ("원호 이동 입력 좌표가 중복됨", "clear"),
    20: ("원호 이동 입력 매개변수 오류", "clear"),
    21: ("점프 이동 매개변수가 한계값을 넘음", "clear"),
    32: ("이동 중 역기구학 계산 이상", "clear"),
    33: ("이동 중 역기구학 계산 오류", "clear"),
    34: ("이동 중 관절 각도가 소프트 한계를 넘음", "clear"),
    64: ("축 1 양(+)방향 한계", "move"),
    65: ("축 1 음(-)방향 한계", "move"),
    66: ("축 2 양(+)방향 한계", "move"),
    67: ("축 2 음(-)방향 한계", "move"),
    68: ("축 3 양(+)방향 한계", "move"),
    69: ("축 3 음(-)방향 한계", "move"),
    70: ("축 4 양(+)방향 한계", "move"),
    71: ("축 4 음(-)방향 한계", "move"),
    72: ("축 2·3 연동 양(+)방향 한계", "move"),
    73: ("축 2·3 연동 음(-)방향 한계", "move"),
    80: ("축 1 스텝 손실(모터가 명령만큼 못 움직임)", "move"),
    81: ("축 2 스텝 손실(모터가 명령만큼 못 움직임)", "move"),
    82: ("축 3 스텝 손실(모터가 명령만큼 못 움직임)", "move"),
    83: ("축 4 스텝 손실(모터가 명령만큼 못 움직임)", "move"),
    96: ("축 1 인코더 선형성 테이블 오류", "move"),
    97: ("축 2 인코더 선형성 테이블 오류", "move"),
    98: ("축 3 인코더 선형성 테이블 오류", "move"),
    99: ("과열 경보", "restart"),
    100: ("타이밍 오류", "move"),
    101: ("축 1 모터 드라이버(TMC2208) 설정 오류", "clear"),
    102: ("축 2 모터 드라이버(TMC2208) 설정 오류", "clear"),
    103: ("축 3 모터 드라이버(TMC2208) 설정 오류", "clear"),
    104: ("파일 시스템 포맷 실패", "restart"),
    105: ("파일 시스템 마운트 실패", "restart"),
}

# 코드 0 = 전원 투입 직후 켜지는 리셋 표시. 모션을 막지 않으므로 경보로 치지 않는다.
_IGNORED = {0}

_HINTS = {
    "clear": "arm.clear_alarms() 로 해제하세요",
    "move": "팔을 작업 범위 안쪽으로 옮긴 뒤 arm.clear_alarms() 로 해제하세요",
    "restart": "소프트웨어로 안 풀립니다 — 팔 전원을 껐다 켜세요(과열이면 식힌 뒤)",
    "unknown": "arm.clear_alarms() 를 먼저 해 보고, 안 되면 팔 전원을 껐다 켜세요",
}


@dataclass(frozen=True)
class Alarm:
    """걸려 있는 경보 하나. ``print(alarm)`` 하면 코드·설명·대처가 한 줄로 나온다."""

    code: int
    message: str
    action: str  # "clear" | "move" | "restart" | "unknown"

    @property
    def hint(self) -> str:
        """이 경보를 풀려면 무엇을 해야 하는지(한국어 한 줄)."""
        return _HINTS[self.action]

    @classmethod
    def from_code(cls, code: int) -> "Alarm":
        message, action = ALARM_TABLE.get(code, ("알 수 없는 경보", "unknown"))
        return cls(code, message, action)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message} → {self.hint}"


def _state_bytes(resp: Any) -> List[int]:
    """``GetAlarmsState`` 응답(여러 모양)을 바이트 정수 리스트로 정규화한다."""
    if resp is None:
        return []
    if isinstance(resp, dict):
        for key in ("state", "alarms", "alarmsState"):
            if key in resp:
                return _state_bytes(resp[key])
        return []
    if isinstance(resp, (bytes, bytearray)):
        return list(resp)
    if isinstance(resp, (list, tuple)):
        out = []
        for v in resp:
            try:
                out.append(int(v) & 0xFF)
            except (TypeError, ValueError):
                out.append(0)
        return out
    return []


def decode_alarms(resp: Any) -> List[Alarm]:
    """``GetAlarmsState`` 응답 → 걸려 있는 :class:`Alarm` 목록(코드 오름차순).

    표에 없는 코드도 버리지 않고 ``action="unknown"`` 으로 돌려준다 — 새 펌웨어가
    낸 경보를 조용히 삼키지 않기 위해서다.
    """
    active: List[Alarm] = []
    for i, byte in enumerate(_state_bytes(resp)):
        if not byte:
            continue
        for bit in range(8):
            code = i * 8 + bit
            if byte & (1 << bit) and code not in _IGNORED:
                active.append(Alarm.from_code(code))
    return active
