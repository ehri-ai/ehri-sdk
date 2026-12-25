from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, replace
from typing import Any, AsyncIterator, Callable, Dict, Iterator, List, Optional

import httpx

from ._errors import EhriConnectionError, EhriError, RateLimitError, error_from_response
from ._models import (
    ApiKey,
    fingerprint_matches,
    AuditPage,
    AuditRecord,
    Decision,
    McpCheck,
    NewApiKey,
    PolicyVersion,
    RateLimit,
    RevokedKey,
    Session,
    Source,
    _from_dict,
)
from ._version import __version__

log = logging.getLogger("ehri")

DEFAULT_BASE_URL = "https://api.ehri.ai"
_RETRYABLE_STATUS = {502, 503, 504}


@dataclass
class _Req:
    method: str
    path: str
    parse: Callable[[Any], Any]
    json: Any = None
    params: Optional[Dict[str, Any]] = None
    idempotent: bool = False
    # For evaluations: enough context to fail closed with a block decision.
    evaluate_session: Optional[str] = None
    evaluate_source: Optional[str] = None


class _Base:
    def __init__(
        self,
        api_key: Optional[str],
        base_url: Optional[str],
        timeout: float,
        max_retries: int,
        on_error: str,
        max_retry_wait: float,
    ) -> None:
        key = (api_key or os.environ.get("EHRI_API_KEY") or "").strip()
        if not key.startswith("ehri_sk_"):
            raise ValueError("An Ehri API key (starting with 'ehri_sk_') is required. Pass api_key= or set EHRI_API_KEY.")
        if on_error not in ("block", "raise"):
            raise ValueError("on_error must be 'block' or 'raise'.")
        self._key = key
        self.base_url = (base_url or os.environ.get("EHRI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.on_error = on_error
        self.max_retry_wait = max_retry_wait
        self.last_rate_limit: Optional[RateLimit] = None
        self._fp_key: Optional[str] = None

    def __repr__(self) -> str:  # never print the key
        return f"{type(self).__name__}(base_url={self.base_url!r}, key=****{self._key[-4:]})"

    @property
    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._key}",
            "User-Agent": f"ehri-python/{__version__}",
            "Accept": "application/json",
        }

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/v1{path}"

    def _record_rate_limit(self, headers: httpx.Headers) -> None:
        try:
            self.last_rate_limit = RateLimit(
                limit=int(headers["x-ratelimit-limit"]),
                remaining=int(headers["x-ratelimit-remaining"]),
                reset=int(headers["x-ratelimit-reset"]),
            )
        except (KeyError, ValueError):
            pass

    def _handle(self, req: _Req, resp: httpx.Response) -> Any:
        self._record_rate_limit(resp.headers)
        try:
            body = resp.json()
        except ValueError:
            body = None
        if 200 <= resp.status_code < 300:
            return req.parse(body)
        raise error_from_response(resp.status_code, body, resp.headers)

    def _retry_wait(self, req: _Req, err: EhriError, attempt: int) -> Optional[float]:
        """Seconds to wait before retrying, or None to stop."""
        if attempt >= self.max_retries:
            return None
        if isinstance(err, RateLimitError):
            # Rejected before any work was done, so retrying is always safe.
            return min(err.retry_after, self.max_retry_wait)
        if req.idempotent and (isinstance(err, EhriConnectionError) or err.status in _RETRYABLE_STATUS):
            return min(0.5 * (2**attempt), self.max_retry_wait)
        return None

    def _fail_closed(self, req: _Req, err: EhriError) -> Decision:
        if req.evaluate_session is None or self.on_error == "raise":
            raise err
        log.warning("Ehri unavailable; failing closed with a block decision: %s", err)
        return Decision._fail_closed(req.evaluate_session, req.evaluate_source or "", err)


# ----------------------------------------------------------------------------
# Resources. Each method builds a request and hands it to the client's _call,
# so the same classes serve the sync client (values) and async client (coroutines).
# ----------------------------------------------------------------------------
class _Sessions:
    def __init__(self, client: Any) -> None:
        self._c = client

    def start(self, agent_id: str, *, model: Optional[str] = None, purpose: Optional[str] = None,
              metadata: Optional[Dict[str, Any]] = None) -> Any:
        """Open a governed session for one agent run."""
        body: Dict[str, Any] = {"agent_id": agent_id}
        if model is not None:
            body["model"] = model
        if purpose is not None:
            body["purpose"] = purpose
        if metadata is not None:
            body["metadata"] = metadata
        client = self._c
        return client._call(_Req("POST", "/session/start", lambda d: replace(_from_dict(Session, d), _client=client), json=body))


class _Audit:
    def __init__(self, client: Any) -> None:
        self._c = client

    def session(self, session_id: str, *, verify: bool = False, limit: int = 500, after_seq: Optional[int] = None) -> Any:
        """One page of a session's records in chain order. ``verify=True`` recomputes the tenant's chain."""
        params: Dict[str, Any] = {"session_id": session_id, "limit": limit, "verify": str(verify).lower()}
        if after_seq is not None:
            params["after_seq"] = after_seq
        return self._c._call(_Req("GET", "/audit/record", AuditPage._parse, params=params, idempotent=True))

    def record(self, evaluation_id: str) -> Any:
        """A single record by its evaluation id."""
        return self._c._call(_Req("GET", "/audit/record", lambda d: AuditRecord._parse(d["records"][0]),
                                  params={"evaluation_id": evaluation_id}, idempotent=True))

    def verify(self, session_id: str) -> Any:
        """Recompute the tenant's hash chain. Returns the page, whose ``verification`` holds the result."""
        return self.session(session_id, verify=True, limit=1)


class _SyncAudit(_Audit):
    def iter_session(self, session_id: str, *, page_size: int = 500) -> Iterator[AuditRecord]:
        """Every record in a session, following pagination."""
        after: Optional[int] = None
        while True:
            page: AuditPage = self.session(session_id, limit=page_size, after_seq=after)
            yield from page.records
            if page.next_after_seq is None:
                return
            after = page.next_after_seq


class _AsyncAudit(_Audit):
    async def iter_session(self, session_id: str, *, page_size: int = 500) -> AsyncIterator[AuditRecord]:
        after: Optional[int] = None
        while True:
            page: AuditPage = await self.session(session_id, limit=page_size, after_seq=after)
            for r in page.records:
                yield r
            if page.next_after_seq is None:
                return
            after = page.next_after_seq


class _Sources:
    def __init__(self, client: Any) -> None:
        self._c = client

    def list(self) -> Any:
        return self._c._call(_Req("GET", "/sources", lambda d: [_from_dict(Source, s) for s in d["sources"]], idempotent=True))

    def register(self, identifier: str, *, name: str, source_type: str, trust_level: str = "unverified",
                 phi_allowed: bool = False, active: bool = True) -> Any:
        """Register a source, or replace it by identifier (admin key required). Omitted fields reset to defaults."""
        body = {"identifier": identifier, "name": name, "source_type": source_type,
                "trust_level": trust_level, "phi_allowed": phi_allowed, "active": active}
        return self._c._call(_Req("PUT", "/sources", lambda d: _from_dict(Source, d["source"]), json=body, idempotent=True))


class _Keys:
    def __init__(self, client: Any) -> None:
        self._c = client

    def list(self) -> Any:
        """The tenant's keys, prefixes only (admin key required)."""
        return self._c._call(_Req("GET", "/keys", lambda d: [_from_dict(ApiKey, k) for k in d["keys"]], idempotent=True))

    def create(self, label: str, *, scope: str = "agent", rate_limit_per_minute: int = 600,
               allowed_sources: Optional[List[str]] = None) -> Any:
        """Issue a new key (admin key required). Defaults to an agent key. The raw key is returned once.

        ``allowed_sources`` locks an agent key to those registered source identifiers: Ehri blocks
        and records any input the key sends from another source. The list is fixed for the key's life.
        """
        body: Dict[str, Any] = {"label": label, "scope": scope, "rate_limit_per_minute": rate_limit_per_minute}
        if allowed_sources is not None:
            body["allowed_sources"] = list(allowed_sources)
        return self._c._call(_Req("POST", "/keys", lambda d: _from_dict(NewApiKey, d), json=body))

    def rotate(self, *, grace_period_hours: int = 24, label: Optional[str] = None) -> Any:
        """Replace the calling key. The old key keeps working for the grace period (0 = revoke now)."""
        body: Dict[str, Any] = {"grace_period_hours": grace_period_hours}
        if label is not None:
            body["label"] = label
        return self._c._call(_Req("POST", "/keys/rotate", lambda d: _from_dict(NewApiKey, d), json=body))

    def revoke(self, key_id: str, *, reason: Optional[str] = None) -> Any:
        """Permanently disable a key, immediately (admin key required)."""
        body: Dict[str, Any] = {"key_id": key_id}
        if reason is not None:
            body["reason"] = reason
        return self._c._call(_Req("POST", "/keys/revoke", lambda d: _from_dict(RevokedKey, d), json=body))


class _Policy:
    def __init__(self, client: Any) -> None:
        self._c = client

    def get(self) -> Any:
        """The decision policy in force (any key). Version 0 means the defaults."""
        return self._c._call(_Req("GET", "/policy", lambda d: _from_dict(PolicyVersion, d), idempotent=True))

    def set(self, policy: Dict[str, Any]) -> Any:
        """Set a new policy version (admin key). Pass the complete policy; omitted sections take defaults.

        Example: ehri.policy.set({"decisions": {"high_trusted_source": "block"}})
        """
        return self._c._call(_Req("PUT", "/policy", lambda d: _from_dict(PolicyVersion, d), json=policy))

    def history(self) -> Any:
        """Every policy version ever set, oldest first (admin key)."""
        return self._c._call(_Req("GET", "/policy/history",
                                  lambda d: [_from_dict(PolicyVersion, v) for v in d["versions"]], idempotent=True))


def _mcp_check_req(body: Dict[str, Any]) -> _Req:
    return _Req("POST", "/mcp/check", McpCheck._parse, json=body,
                evaluate_session=body["session_id"], evaluate_source=body["server"]["identifier"])


def _evaluate_req(session_id: str, source: str, content: str, content_type: str) -> _Req:
    return _Req(
        "POST",
        "/input/evaluate",
        Decision._parse,
        json={"session_id": session_id, "source": {"identifier": source}, "content": content, "content_type": content_type},
        evaluate_session=session_id,
        evaluate_source=source,
    )


# ----------------------------------------------------------------------------
# Clients
# ----------------------------------------------------------------------------
class Ehri(_Base):
    """Synchronous Ehri client.

    >>> ehri = Ehri()                       # reads EHRI_API_KEY
    >>> session = ehri.sessions.start("prior-auth-agent", model="gpt-4o")
    >>> decision = session.evaluate(source="patient-portal", content=message)
    >>> if decision.blocked: ...

    ``on_error="block"`` (default): if Ehri cannot be reached, ``evaluate`` returns a
    block decision with ``degraded=True`` instead of raising, so an outage never lets an
    unchecked input through. Use ``on_error="raise"`` to receive the exception instead.
    """

    def __init__(self, api_key: Optional[str] = None, *, base_url: Optional[str] = None, timeout: float = 10.0,
                 max_retries: int = 2, on_error: str = "block", max_retry_wait: float = 10.0,
                 http_client: Optional[httpx.Client] = None) -> None:
        super().__init__(api_key, base_url, timeout, max_retries, on_error, max_retry_wait)
        self._http = http_client or httpx.Client(timeout=timeout)
        self.sessions = _Sessions(self)
        self.audit = _SyncAudit(self)
        self.sources = _Sources(self)
        self.keys = _Keys(self)
        self.policy = _Policy(self)

    def evaluate(self, session_id: str, *, source: str, content: str, content_type: str = "text") -> Decision:
        """Inspect, record, and return a decision for one input."""
        return self._call(_evaluate_req(session_id, source, content, content_type))

    def mcp_check(self, body: Dict[str, Any]) -> Any:
        """Check one MCP message (see ``ehri.mcp``). Fails closed with a block ``Decision`` if Ehri is unreachable."""
        return self._call(_mcp_check_req(body))

    def fingerprint_key(self) -> str:
        """Your tenant's key for verifying content fingerprints (fetched once, then cached). Keep it secret."""
        if self._fp_key is None:
            self._fp_key = self._call(_Req("GET", "/fingerprint-key", lambda d: d["key"], idempotent=True))
        return self._fp_key

    def verify_content(self, item: Any, content: str) -> bool:
        """True if ``content`` is exactly the input behind a Decision or AuditRecord."""
        stored = item.record.fingerprint if isinstance(item, Decision) and item.record else getattr(item, "fingerprint", None)
        if stored and ":" not in stored:
            return fingerprint_matches(stored, content)
        return fingerprint_matches(stored, content, self.fingerprint_key())

    def _call(self, req: _Req) -> Any:
        attempt = 0
        while True:
            try:
                resp = self._http.request(req.method, self._url(req.path), json=req.json, params=req.params,
                                          headers=self._headers)
                return self._handle(req, resp)
            except httpx.HTTPError as exc:
                err: EhriError = EhriConnectionError(f"Could not reach Ehri: {exc}")
            except EhriError as exc:
                err = exc
            wait = self._retry_wait(req, err, attempt)
            if wait is None:
                return self._fail_closed(req, err)
            time.sleep(wait)
            attempt += 1

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Ehri":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class AsyncEhri(_Base):
    """Asynchronous Ehri client. Same interface as ``Ehri``; every call is awaited."""

    def __init__(self, api_key: Optional[str] = None, *, base_url: Optional[str] = None, timeout: float = 10.0,
                 max_retries: int = 2, on_error: str = "block", max_retry_wait: float = 10.0,
                 http_client: Optional[httpx.AsyncClient] = None) -> None:
        super().__init__(api_key, base_url, timeout, max_retries, on_error, max_retry_wait)
        self._http = http_client or httpx.AsyncClient(timeout=timeout)
        self.sessions = _Sessions(self)
        self.audit = _AsyncAudit(self)
        self.sources = _Sources(self)
        self.keys = _Keys(self)
        self.policy = _Policy(self)

    async def evaluate(self, session_id: str, *, source: str, content: str, content_type: str = "text") -> Decision:
        return await self._call(_evaluate_req(session_id, source, content, content_type))

    async def mcp_check(self, body: Dict[str, Any]) -> Any:
        return await self._call(_mcp_check_req(body))

    async def fingerprint_key(self) -> str:
        if self._fp_key is None:
            self._fp_key = await self._call(_Req("GET", "/fingerprint-key", lambda d: d["key"], idempotent=True))
        return self._fp_key

    async def verify_content(self, item: Any, content: str) -> bool:
        stored = item.record.fingerprint if isinstance(item, Decision) and item.record else getattr(item, "fingerprint", None)
        if stored and ":" not in stored:
            return fingerprint_matches(stored, content)
        return fingerprint_matches(stored, content, await self.fingerprint_key())

    async def _call(self, req: _Req) -> Any:
        attempt = 0
        while True:
            try:
                resp = await self._http.request(req.method, self._url(req.path), json=req.json, params=req.params,
                                                headers=self._headers)
                return self._handle(req, resp)
            except httpx.HTTPError as exc:
                err: EhriError = EhriConnectionError(f"Could not reach Ehri: {exc}")
            except EhriError as exc:
                err = exc
            wait = self._retry_wait(req, err, attempt)
            if wait is None:
                return self._fail_closed(req, err)
            await asyncio.sleep(wait)
            attempt += 1

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncEhri":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


__all__: List[str] = ["AsyncEhri", "Ehri", "DEFAULT_BASE_URL"]
