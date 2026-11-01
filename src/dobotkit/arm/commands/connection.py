"""Connection and on-device command-queue RPC wrappers."""
from __future__ import annotations
from typing import Any, List, cast
from dobotkit.arm.commands._base import _Base


class ConnectionMixin(_Base):
    """Connect/disconnect the arm and control its queued-command queue."""

    # -- connection --
    def search(self) -> List[Any]:
        return cast(List[Any], self._client.call("Magician.SearchDobot"))

    def connect(self) -> Any:
        return self._call("ConnectDobot")

    def disconnect(self) -> Any:
        return self._call("DisconnectDobot")

    # -- queue --
    def queue_clear(self) -> Any:
        return self._call("QueuedCmdClear")

    def queue_start(self) -> Any:
        return self._call("QueuedCmdStart")

    def queue_stop(self) -> Any:
        return self._call("QueuedCmdStop")

    def current_index(self) -> int:
        resp = self._call("GetQueuedCmdCurrentIndex")
        return self._queued_index(resp)

    def wait_until_idle(self, timeout: float = 30.0, poll: float = 0.05) -> bool:
        """큐에 넣은 명령이 **실제로 다 실행될 때까지** 기다린다. 다 됐으면 True.

        왜 필요한가 (2026-11-01 실측)
        -----------------------------
        ``move_to``/``grip``/``suck``/``pump_off`` 는 모두 **큐에 넣고 즉시 반환**한다
        (``home`` 만 예외로 기다린다). 그래서 학생 코드가

            arm.grip(True); arm.grip(False); arm.pump_off()

        처럼 끝나면 세 명령이 큐에 들어간 채로 스크립트가 끝나 버리고, 뒷정리가
        큐를 비우면서 **집게가 아예 움직이지 않는다**. "프로그램이 안 돈다"로 보였던 것의 정체다.
        """
        import time

        target = self._last_queued
        if target <= 0:
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.current_index() >= target:
                    return True
            except Exception:
                return False      # 연결이 끊겼으면 더 기다릴 의미가 없다
            time.sleep(poll)
        return False
