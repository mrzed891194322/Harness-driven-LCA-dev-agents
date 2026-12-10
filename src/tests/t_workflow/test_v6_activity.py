"""v6 events (message_sent / deliver / check_failed) show up as activity notes."""
from backend.workflow.activity import items


def test_v6_event_notes():
    ev = [{"seq": 1, "kind": "message_sent", "node": "a", "rev": 0, "agent": "orchestrator", "frm": "orchestrator",
           "to": "writer", "intent": "dispatch"},
          {"seq": 2, "kind": "check_failed", "node": "a", "rev": 0, "retries": 1},
          {"seq": 3, "kind": "deliver", "node": "a", "rev": 0, "exit": "submit"}]
    out = [(i["text"], i["is_error"]) for i in items(ev)]
    assert out == [("a / orchestrator → writer：dispatch", False), ("a 产物校验未通过，退回编排者（第 1 次）", True),
                   ("a / 编排者交付：submit", False)]
