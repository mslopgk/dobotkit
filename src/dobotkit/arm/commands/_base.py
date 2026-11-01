"""Shared base for the arm's DobotLink RPC command mixins."""
from __future__ import annotations
from typing import Any, Optional
from dobotkit.link import DobotLinkClient


class _Base:
    """Connection state and the shared ``_call`` / ``_queued_index`` primitives."""

    def __init__(self, client: DobotLinkClient, port_name: str) -> None:
        self._client = client
        self.port_name = port_name
        # 마지막으로 큐에 들어간 명령의 인덱스. 큐가 어디까지 실행됐는지 비교하는 기준이다
        # (wait_until_idle). 큐에 올라간 명령은 응답에 queuedCmdIndex 를 담아 준다.
        self._last_queued = 0

    def _call(self, func: str, *, call_timeout: Optional[float] = None, **params: Any) -> Any:
        params["portName"] = self.port_name
        resp = self._client.call(f"Magician.{func}", call_timeout=call_timeout, **params)
        # 큐에 올라간 명령이면 인덱스를 기억해 둔다. 한 곳에서 잡아야 빠짐이 없다.
        if isinstance(resp, dict) and "queuedCmdIndex" in resp:
            try:
                self._last_queued = max(self._last_queued, int(resp["queuedCmdIndex"]))
            except (TypeError, ValueError):
                pass
        return resp

    def _queued_index(self, resp: Any) -> int:
        return int(resp.get("queuedCmdIndex", 0)) if isinstance(resp, dict) else int(resp or 0)
