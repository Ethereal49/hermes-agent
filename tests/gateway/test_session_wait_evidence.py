"""The drain binds network-wait evidence only for a native foreground Telegram turn, under the claim's own fence,
for its own top-level agent."""
from types import SimpleNamespace

from agent.turn_wait_evidence import admission_wait
from gateway.config import Platform
from gateway import session_ingress


class _Admissions:
    def __init__(self):
        self.calls = []

    def record_wait(self, **kw):
        self.calls.append(("record", kw))

    def clear_wait(self, **kw):
        self.calls.append(("clear", kw))


def _authority(admissions, lineage=None):
    lineage = lineage or {"tip": "root", "root": "root"}
    return SimpleNamespace(epoch=7, logical_owner=lambda sid: lineage.get(sid, sid), _store=SimpleNamespace(admissions=admissions))


def _row(**payload):
    return {"admission_id": "adm1", "generation": 3, "payload": payload or {"native_text_v1": {"text": "secret words"}}}


def _bound(monkeypatch, authority, row, platform=Platform.TELEGRAM, internal=False):
    monkeypatch.setattr(session_ingress, "authority_persistence", lambda a: a._store)
    with session_ingress._wait_evidence(authority, SimpleNamespace(session_id="root"), row,
                                        SimpleNamespace(platform=platform), SimpleNamespace(internal=internal)):
        return admission_wait.get()


def test_a_native_telegram_turn_binds_its_claims_fence(monkeypatch):
    admissions = _Admissions()
    binding = _bound(monkeypatch, _authority(admissions), _row())
    assert admission_wait.get() is None  # bound only for the turn
    agent = SimpleNamespace(platform="telegram", _delegate_depth=0, session_id="tip")  # compressed mid-turn
    assert binding.owns(agent)
    binding.record(10.0, 70.0)
    binding.clear()
    fence = {"epoch": 7, "admission_id": "adm1", "generation": 3}
    assert admissions.calls == [("record", {**fence, "first_observed_at": 10.0, "deadline_at": 70.0}),
                                ("clear", fence)]
    assert "secret" not in repr(admissions.calls)


def test_subagents_other_lineages_and_platforms_are_not_this_turn(monkeypatch):
    binding = _bound(monkeypatch, _authority(_Admissions()), _row())
    assert not binding.owns(SimpleNamespace(platform="telegram", _delegate_depth=1, session_id="tip"))
    assert not binding.owns(SimpleNamespace(platform="subagent", _delegate_depth=0, session_id="tip"))
    assert not binding.owns(SimpleNamespace(platform="telegram", _delegate_depth=0, session_id="sibling"))


def test_unsupported_rows_bind_nothing(monkeypatch):
    authority = _authority(_Admissions())
    assert _bound(monkeypatch, authority, _row(text="api"), platform=Platform.TELEGRAM) is None
    assert _bound(monkeypatch, authority, _row(), platform=Platform.API_SERVER) is None
    assert _bound(monkeypatch, authority, _row(), platform=Platform.DISCORD) is None
    assert _bound(monkeypatch, authority, _row(), internal=True) is None
    assert _bound(monkeypatch, authority, {**_row(), "generation": None}) is None
