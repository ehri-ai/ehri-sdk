"""Unit tests against a mocked Ehri API (no network)."""
import json

import httpx
import pytest

import ehri
from ehri import AsyncEhri, Ehri

KEY = "ehri_sk_" + "0" * 48
SID = "11111111-1111-1111-1111-111111111111"
RATE = {"x-ratelimit-limit": "600", "x-ratelimit-remaining": "599", "x-ratelimit-reset": "1800000000"}


def evaluate_body(decision="allow", findings=(), content="hello"):
    return {
        "evaluation_id": "e1", "session_id": SID, "decision": decision,
        "trust_tag": "verified" if decision == "allow" else "suspect",
        "findings": [{"code": c, "severity": "high", "message": "m"} for c in findings],
        "source": {"identifier": "epic-prod", "registered": True, "trust_level": "verified"},
        "record": {"hash": "a" * 64, "prev_hash": "0" * 64, "recorded_at": "2026-10-15T18:30:12.442764Z",
                   "content_sha256": ehri.content_sha256(content)},
        "engine_version": "ehri-rules-0.1.0", "latency_ms": 20, "some_future_field": True,
    }


def client_with(handler, **kw):
    return Ehri(KEY, base_url="https://ehri.test", http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                max_retry_wait=0.01, **kw)


def test_requires_a_valid_key(monkeypatch):
    monkeypatch.delenv("EHRI_API_KEY", raising=False)
    with pytest.raises(ValueError):
        Ehri()
    with pytest.raises(ValueError):
        Ehri("sk-not-ehri")


def test_reads_key_from_environment_and_never_prints_it(monkeypatch):
    monkeypatch.setenv("EHRI_API_KEY", KEY)
    c = Ehri()
    assert KEY not in repr(c)
    assert repr(c).endswith("****0000)")


def test_session_then_evaluate_sends_the_right_request():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/api/v1/session/start":
            return httpx.Response(201, json={"session_id": SID, "agent_id": "pa", "model": "gpt-4o",
                                             "purpose": None, "started_at": "2026-10-15T18:00:00.000Z"}, headers=RATE)
        return httpx.Response(200, json=evaluate_body(content="BP 120/80"), headers=RATE)

    c = client_with(handler)
    s = c.sessions.start("pa", model="gpt-4o")
    d = s.evaluate(source="epic-prod", content="BP 120/80")

    assert s.id == SID and s.model == "gpt-4o"
    assert seen[1].headers["authorization"] == f"Bearer {KEY}"
    assert seen[1].headers["user-agent"].startswith("ehri-python/")
    assert json.loads(seen[1].content) == {"session_id": SID, "source": {"identifier": "epic-prod"},
                                           "content": "BP 120/80", "content_type": "text"}
    assert d.allowed and not d.blocked and d.codes == []
    assert d.matches("BP 120/80") and not d.matches("BP 120/81")
    assert c.last_rate_limit == ehri.RateLimit(limit=600, remaining=599, reset=1800000000)


def test_block_decision_and_raise_if_blocked():
    c = client_with(lambda r: httpx.Response(200, json=evaluate_body("block", ["INJECTION_OVERRIDE"])))
    d = c.evaluate(SID, source="patient-portal", content="hello")
    assert d.blocked and d.codes == ["INJECTION_OVERRIDE"]
    with pytest.raises(ehri.InputBlocked) as exc:
        d.raise_if_blocked()
    assert exc.value.decision is d
    assert "INJECTION_OVERRIDE" in str(exc.value)


def test_flag_does_not_raise():
    c = client_with(lambda r: httpx.Response(200, json=evaluate_body("flag", ["SOURCE_UNREGISTERED"])))
    assert c.evaluate(SID, source="x", content="hello").raise_if_blocked().flagged


def test_fails_closed_when_ehri_is_unreachable():
    def handler(req):
        raise httpx.ConnectError("down")

    d = client_with(handler).evaluate(SID, source="patient-portal", content="hello")
    assert d.blocked and d.degraded
    assert isinstance(d.error, ehri.EhriConnectionError)
    assert d.record is None
    with pytest.raises(ehri.InputBlocked):
        d.raise_if_blocked()


def test_fails_closed_on_server_error_without_retrying_the_evaluation():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503, json={"error": {"code": "record_unavailable", "message": "x"}, "decision": "block"})

    d = client_with(handler).evaluate(SID, source="s", content="hello")
    assert d.blocked and d.degraded and isinstance(d.error, ehri.ServiceUnavailableError)
    assert len(calls) == 1


def test_on_error_raise_surfaces_the_exception():
    def handler(req):
        raise httpx.ConnectError("down")

    with pytest.raises(ehri.EhriConnectionError):
        client_with(handler, on_error="raise").evaluate(SID, source="s", content="hello")


def test_retries_after_rate_limit_then_succeeds():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"code": "rate_limited", "message": "slow down"}},
                                  headers={"retry-after": "1"})
        return httpx.Response(200, json=evaluate_body())

    d = client_with(handler).evaluate(SID, source="s", content="hello")
    assert d.allowed and len(calls) == 2


def test_retries_idempotent_reads_on_transient_failure():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(502)
        return httpx.Response(200, json={"sources": []})

    assert client_with(handler).sources.list() == [] and len(calls) == 3


def test_maps_errors_to_typed_exceptions():
    for status, cls in [(401, ehri.AuthenticationError), (403, ehri.PermissionDeniedError),
                        (404, ehri.NotFoundError), (409, ehri.ConflictError), (400, ehri.BadRequestError)]:
        c = client_with(lambda r, s=status: httpx.Response(s, json={"error": {"code": "c", "message": "msg"}}))
        with pytest.raises(cls) as exc:
            c.keys.list()
        assert exc.value.status == status and exc.value.code == "c"


def test_audit_pagination_follows_next_after_seq():
    pages = {
        None: {"records": [{"seq": 1}], "next_after_seq": 1},
        "1": {"records": [{"seq": 2}], "next_after_seq": None},
    }

    def rec(seq):
        return {"seq": seq, "id": f"r{seq}", "session_id": SID, "source_identifier": "s", "content_sha256": "c",
                "content_length": 1, "content_type": "text", "trust_tag": "verified", "decision": "allow",
                "findings": [], "engine_version": "v", "created_at": "t", "prev_hash": "p", "record_hash": "h"}

    def handler(req):
        page = pages[req.url.params.get("after_seq")]
        return httpx.Response(200, json={"records": [rec(r["seq"]) for r in page["records"]],
                                         "next_after_seq": page["next_after_seq"]})

    assert [r.seq for r in client_with(handler).audit.iter_session(SID, page_size=1)] == [1, 2]


def test_new_key_is_hidden_from_repr():
    c = client_with(lambda r: httpx.Response(201, json={"api_key": "ehri_sk_" + "f" * 48, "key_id": "k",
                                                         "key_prefix": "ehri_sk_ffff", "scope": "agent",
                                                         "label": "bot", "rate_limit_per_minute": 600}))
    k = c.keys.create("bot")
    assert k.api_key.startswith("ehri_sk_") and "ffffffff" not in repr(k)


def test_keyed_fingerprints_verify_with_the_tenant_key():
    import hashlib, hmac as _hmac
    key = "ab" * 32
    content = "DOB 03/14/1962"
    fp = "hmac-sha256-v1:" + _hmac.new(bytes.fromhex(key), content.encode(), hashlib.sha256).hexdigest()
    body = evaluate_body(content=content)
    body["record"] = {**body["record"], "content_fingerprint": fp, "fingerprint_alg": "hmac-sha256-v1"}
    del body["record"]["content_sha256"]
    key_calls = []

    def handler(req):
        if req.url.path.endswith("/fingerprint-key"):
            key_calls.append(1)
            return httpx.Response(200, json={"alg": "hmac-sha256-v1", "key": key})
        return httpx.Response(200, json=body)

    c = client_with(handler)
    d = c.evaluate(SID, source="s", content=content)
    with pytest.raises(ValueError):
        d.matches(content)                      # keyed: needs the tenant key
    assert d.matches(content, key=key)
    assert c.verify_content(d, content) and not c.verify_content(d, "DOB 03/14/1963")
    assert len(key_calls) == 1                  # fetched once, then cached
    assert not ehri.fingerprint_matches(fp, content, key="cd" * 32)


def test_legacy_sha256_records_still_verify_without_a_key():
    c = client_with(lambda r: httpx.Response(200, json=evaluate_body(content="old")))
    d = c.evaluate(SID, source="s", content="old")
    assert d.matches("old") and c.verify_content(d, "old")


def test_policy_get_set_and_history():
    sent = []

    def handler(req):
        sent.append((req.method, req.url.path, req.content))
        if req.url.path.endswith("/policy/history"):
            return httpx.Response(200, json={"versions": [{"version": 1, "policy": {}, "policy_hash": "h"}]})
        if req.method == "PUT":
            return httpx.Response(201, json={"version": 2, "engine_version": "ehri-rules-0.1.0+policy.2", "policy": {"decisions": {}}})
        return httpx.Response(200, json={"version": 0, "policy": {}, "defaults": {}, "configurable_codes": ["X"], "locked": {}})

    c = client_with(handler)
    assert c.policy.get().version == 0
    v = c.policy.set({"decisions": {"high_trusted_source": "block"}})
    assert v.version == 2 and v.engine_version.endswith("+policy.2")
    assert json.loads(sent[1][2]) == {"decisions": {"high_trusted_source": "block"}}
    assert [h.version for h in c.policy.history()] == [1]


def test_decision_reports_its_policy_version():
    body = evaluate_body()
    body["policy_version"] = 3
    d = client_with(lambda r: httpx.Response(200, json=body)).evaluate(SID, source="s", content="hello")
    assert d.policy_version == 3


async def test_async_client_mirrors_the_sync_one():
    def handler(req):
        if req.url.path.endswith("/session/start"):
            return httpx.Response(201, json={"session_id": SID, "agent_id": "pa", "started_at": "t"})
        return httpx.Response(200, json=evaluate_body("block", ["INJECTION_ROLE"]))

    async with AsyncEhri(KEY, base_url="https://ehri.test",
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as c:
        s = await c.sessions.start("pa")
        d = await s.evaluate(source="portal", content="hello")
        assert d.blocked and d.codes == ["INJECTION_ROLE"]


async def test_async_fails_closed():
    def handler(req):
        raise httpx.ReadTimeout("slow")

    async with AsyncEhri(KEY, base_url="https://ehri.test",
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as c:
        d = await c.evaluate(SID, source="s", content="x")
        assert d.blocked and d.degraded


def test_keys_can_be_locked_to_sources():
    seen = []

    def handler(req: httpx.Request):
        seen.append(json.loads(req.content))
        return httpx.Response(201, json={"api_key": KEY, "key_id": "k1", "key_prefix": KEY[:12], "scope": "agent",
                                         "label": "intake", "allowed_sources": ["fax-intake"]}, headers=RATE)

    c = client_with(handler)
    k = c.keys.create("intake", allowed_sources=["fax-intake"])
    assert seen[0]["allowed_sources"] == ["fax-intake"]
    assert k.allowed_sources == ["fax-intake"]
    c.keys.create("open")
    assert "allowed_sources" not in seen[1]
