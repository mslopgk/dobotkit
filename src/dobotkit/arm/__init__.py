"""dobotkit.arm -- robot arm control with one API across different machines.

이 서브패키지는 **기기마다 다른 통신 방법을 같은 메서드 이름 뒤에 숨긴다.**
그래서 수업 코드와 AI 도우미 스킬은 어느 팔이 붙어 있어도 그대로 돌아간다 --
``connect`` / ``home`` / ``move_to`` / ``move_relative`` / ``pick_and_place`` /
``grip`` / ``set_speed`` / ``clear_alarms`` / ``get_pose`` 는 양쪽에 다 있다.

지원 기기:

* :class:`~dobotkit.arm.magicianlite.MagicianLite` -- 4축 Magician Lite,
  **DobotLink**(로컬 WebSocket JSON-RPC) 경유. 실기 검증 완료.
  ``.io`` / ``.sensors`` / ``.effector`` 그룹을 함께 제공한다.
* :class:`~dobotkit.arm.magiciane6.MagicianE6` -- 6축 Magician E6,
  **V4 컨트롤러 TCP 소켓**(포트 29999) 직결. ⚠️ **실기 미검증**(2026-12-10) --
  그 모듈의 ``UNVERIFIED`` 를 먼저 읽어라.

두 기기의 공통 안전층은 **바닥 하한(z_floor)** 이다. z 를 과하게 내리면 팔이
책상을 밀어 본체가 들리는데(현장 최우선 요구), 양쪽 모듈이 같은 방식으로
막는다 -- 예외를 던지지 않고 하한에서 **잘라낸다.**

Names are resolved through a module-level :func:`__getattr__` (PEP 562) so
that merely importing :mod:`dobotkit.arm` does not eagerly pull in
``websockets``; that dependency is imported only when the class is first
accessed.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - for type checkers only, not imported at runtime
    from .magicianlite import MagicianLite

# Public name -> (submodule, attribute). Deferred to first access so importing
# this subpackage never eagerly imports ``websockets``.
_LAZY = {
    "MagicianLite": ("dobotkit.arm.magicianlite", "MagicianLite"),
    # E6 는 ``websockets`` 가 아니라 표준 ``socket`` 만 쓴다. 그래도 지연 적재에
    # 함께 둔다 -- 이름을 한 곳에서만 관리하고, 한쪽 모듈이 깨져도 다른 쪽은 쓴다.
    "MagicianE6": ("dobotkit.arm.magiciane6", "MagicianE6"),
}

__all__ = ["MagicianLite", "MagicianE6"]


def __getattr__(name: str) -> Any:
    """Lazily resolve the arm classes on first access (PEP 562)."""
    target = _LAZY.get(name)
    if target is not None:
        import importlib

        module_name, attr = target
        value = getattr(importlib.import_module(module_name), attr)
        globals()[name] = value  # cache so repeat access skips the import machinery
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))
