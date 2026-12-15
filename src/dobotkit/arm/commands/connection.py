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
        """ConnectDobot. **이미 열린 장치면 성공으로 본다.**

        왜 (2026-12-15 현장 보고 · 국립부산과학관)
        ------------------------------------------
        선생님이 A2 틱택토를 아예 못 열었다. 실행 출력에 이것만 떴다::

            DobotLinkError: ... 'ConnectDobot': {'code': 6, 'message':
            'An error occurred while attempting to open an already opened device'}

        DobotLink 는 한 로봇을 한 쪽만 쥘 수 있다. 그래서 로봇 탭이 이미 열어 둔
        상태이거나 앞 실행이 남긴 연결이 있으면 이 오류가 난다. **그런데 장치는
        이미 열려 있으므로 그냥 쓰면 된다** — 로봇 탭(``scripts/robot_bridge.py``
        의 ``_connect_tolerant``)은 진작 그렇게 하고 있었고, 그래서 패널은 멀쩡히
        움직이는데 **학생 코드만 죽었다.**

        그 관용 처리를 여기로 옮긴다. 이제 학생 코드·예제·AI 도우미가 써 준 코드가
        전부 같은 혜택을 받는다. 'already' 가 아닌 오류는 그대로 올린다 — 포트가
        틀렸거나 DobotLink 가 꺼진 것은 진짜 알려야 할 고장이다.
        """
        from dobotkit.exceptions import DobotLinkError

        try:
            return self._call("ConnectDobot")
        except DobotLinkError as e:
            if "already" not in str(e).lower():
                raise
            return None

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
