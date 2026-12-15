from tests.conftest import FakeClient
from dobotkit.arm.commands import ArmCommands


def test_connect_sends_portname():
    c = FakeClient(results={"Magician.ConnectDobot": {"firmwareName": "Dobot"}})
    cmd = ArmCommands(c, "COM8")
    assert cmd.connect() == {"firmwareName": "Dobot"}
    assert c.find_call("Magician.ConnectDobot") == ("Magician.ConnectDobot", {"portName": "COM8"})


def test_search_sends_no_portname():
    c = FakeClient(results={"Magician.SearchDobot": [{"portName": "COM8"}]})
    assert ArmCommands(c, "COM8").search() == [{"portName": "COM8"}]
    assert c.find_call("Magician.SearchDobot") == ("Magician.SearchDobot", {})


def test_current_index_reads_field():
    c = FakeClient(results={"Magician.GetQueuedCmdCurrentIndex": {"queuedCmdIndex": 7}})
    assert ArmCommands(c, "COM8").current_index() == 7


# ── 이미 열린 장치 (2026-12-15 현장: 틱택토가 아예 안 열렸다) ──────────────

def test_connect_treats_already_opened_as_success():
    """DobotLink 는 한 로봇을 한 쪽만 쥔다. 로봇 탭이 이미 열어 둔 상태면
    ConnectDobot 이 code 6 'already opened' 를 낸다 — 그래도 장치는 열려
    있으므로 쓰면 된다. 예전에는 여기서 학생 코드만 죽었다."""
    from dobotkit.exceptions import DobotLinkError

    class Boom:
        def __init__(self):
            self.calls = []

        def call(self, name, **kw):
            self.calls.append(name)
            if name.endswith("ConnectDobot"):
                raise DobotLinkError(
                    "DobotLink error for 'dobotlink.Magician.ConnectDobot': "
                    "{'code': 6, 'message': 'An error occurred while attempting "
                    "to open an already opened device in this object.'}"
                )
            return {}

    c = ArmCommands(Boom(), "COM3")
    assert c.connect() is None          # 예외가 아니라 조용히 성공


def test_connect_still_raises_other_errors():
    """포트가 틀렸거나 DobotLink 가 꺼진 것은 진짜 고장이라 그대로 올려야 한다."""
    from dobotkit.exceptions import DobotLinkError

    class Boom:
        def call(self, name, **kw):
            raise DobotLinkError("device not found on COM99")

    c = ArmCommands(Boom(), "COM99")
    try:
        c.connect()
    except DobotLinkError as e:
        assert "not found" in str(e)
    else:
        raise AssertionError("다른 오류는 그대로 올라와야 한다")
