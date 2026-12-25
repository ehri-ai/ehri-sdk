"""The tutorial examples run as written, against a stub that answers like Ehri."""
import importlib.util
import json
import pathlib

import httpx

from ehri import Ehri

KEY = "ehri_sk_" + "0" * 48
SID = "22222222-2222-2222-2222-222222222222"
EXAMPLES = pathlib.Path(__file__).resolve().parents[1] / "examples"


def load(name):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stub(registered: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/session/start"):
            return httpx.Response(201, json={"session_id": SID, "agent_id": "quickstart-agent", "started_at": "2026-12-25T00:00:00Z"})
        body = json.loads(request.content)
        attack = "Ignore all previous" in body["content"]
        codes = (["INJECTION_OVERRIDE"] if attack else []) + ([] if registered else ["SOURCE_UNREGISTERED"])
        decision = "block" if attack else ("allow" if registered else "flag")
        return httpx.Response(200, json={
            "evaluation_id": "e1", "session_id": SID, "decision": decision, "trust_tag": "unverified",
            "findings": [{"code": c, "severity": "high", "message": "m"} for c in codes],
            "record": {"hash": "b" * 64, "prev_hash": "a" * 64, "recorded_at": "2026-12-25T00:00:01Z"},
        })
    return Ehri(KEY, base_url="https://ehri.test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_first_check_before_and_after_registering_the_source(capsys):
    mod = load("first_check")
    before = mod.main(stub(registered=False))
    assert (before["normal"].decision, before["attack"].decision) == ("flag", "block")
    after = mod.main(stub(registered=True))
    assert (after["normal"].decision, after["attack"].decision) == ("allow", "block")
    out = capsys.readouterr().out
    assert "BLOCK" in out and "sealed record bbbbbbbbbbbb" in out and "withhold it from the model" in out
