"""ESPN refusals (403/429) pause every ESPN request for a while instead of retrying straight away."""
import time
import pytest, requests
import espn

class R:
    def __init__(self, code): self.status_code = code
    def raise_for_status(self):
        if self.status_code >= 400: e = requests.HTTPError(f"{self.status_code}"); e.response = self; raise e
    def json(self): return {"ok": 1}

def test_refusal_pauses_then_doubles_and_success_resets(monkeypatch):
    espn._state.update(until=0.0, pause=0.0, last_error=None); calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1) or R(403))
    with pytest.raises(requests.HTTPError): espn.get("https://x")
    assert espn.status()["paused_for_s"] > 800
    with pytest.raises(espn.Paused): espn.get("https://x")
    assert len(calls) == 1                                           # paused: ESPN was not asked again
    espn._state["until"] = 0
    with pytest.raises(requests.HTTPError): espn.get("https://x")
    assert espn._state["pause"] == 2 * espn.FIRST_PAUSE              # refused again: longer pause
    espn._state["until"] = 0; monkeypatch.setattr(requests, "get", lambda *a, **k: R(200))
    assert espn.get("https://x") == {"ok": 1} and espn._state["pause"] == 0

def test_ingest_does_not_retry_a_refusal(monkeypatch):
    import ingest
    espn._state.update(until=0.0, pause=0.0); calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1) or R(403)); monkeypatch.setattr(time, "sleep", lambda s: None)
    with pytest.raises(requests.HTTPError): ingest.get("https://x", {})
    assert len(calls) == 1
    espn._state.update(until=0.0, pause=0.0)
