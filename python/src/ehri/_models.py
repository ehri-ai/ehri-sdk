from __future__ import annotations

import dataclasses
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Type, TypeVar

from ._errors import EhriError, InputBlocked

if TYPE_CHECKING:
    from ._client import AsyncEhri, Ehri

T = TypeVar("T")


def _from_dict(cls: Type[T], data: Dict[str, Any]) -> T:
    """Build a dataclass from an API object, ignoring fields this SDK version does not know."""
    names = {f.name for f in dataclasses.fields(cls) if f.init}  # type: ignore[arg-type]
    return cls(**{k: v for k, v in data.items() if k in names})


def content_sha256(content: str) -> str:
    """Plain SHA-256 of the UTF-8 content (the format of records written before Ehri 0.4.0)."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


FINGERPRINT_ALG = "hmac-sha256-v1"


def fingerprint_matches(stored: Optional[str], content: str, key: Optional[str] = None) -> bool:
    """True if ``content`` is exactly the input behind a stored fingerprint.

    Records from Ehri 0.4.0 on are keyed ("hmac-sha256-v1:<hex>") and need your
    tenant's fingerprint key (``Ehri.fingerprint_key()``); older records are plain
    SHA-256 and need no key. Ehri never stores the content itself.
    """
    if not stored:
        return False
    alg, sep, digest = stored.partition(":")
    if not sep:
        return hmac.compare_digest(stored, content_sha256(content))
    if alg != FINGERPRINT_ALG:
        return False
    if key is None:
        raise ValueError("This record uses a keyed fingerprint. Use ehri.verify_content(...) or pass key=ehri.fingerprint_key().")
    mac = hmac.new(bytes.fromhex(key), content.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, mac)


@dataclass(frozen=True)
class RateLimit:
    limit: int
    remaining: int
    reset: int
    """Unix time (seconds) when the current one-minute window resets."""


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str


@dataclass(frozen=True)
class SourceInfo:
    identifier: str
    registered: bool
    trust_level: str


@dataclass(frozen=True)
class RecordRef:
    hash: str
    prev_hash: str
    recorded_at: str
    content_fingerprint: Optional[str] = None
    fingerprint_alg: Optional[str] = None
    content_sha256: Optional[str] = None
    """Deprecated: present only on responses from Ehri before 0.4.0."""

    @property
    def fingerprint(self) -> Optional[str]:
        return self.content_fingerprint or self.content_sha256


@dataclass(frozen=True)
class Decision:
    """Ehri's verdict on one input. It was recorded before it was returned to you."""

    decision: str
    """"allow", "flag", or "block"."""
    trust_tag: str
    findings: List[Finding]
    session_id: str
    evaluation_id: Optional[str] = None
    source: Optional[SourceInfo] = None
    record: Optional[RecordRef] = None
    engine_version: Optional[str] = None
    latency_ms: Optional[int] = None
    policy_version: Optional[int] = None
    """The tenant policy version that produced this decision (0 = defaults)."""
    degraded: bool = False
    """True when Ehri could not be reached and the SDK failed closed. Nothing was recorded."""
    error: Optional[EhriError] = field(default=None, compare=False, repr=False)

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"

    @property
    def flagged(self) -> bool:
        return self.decision == "flag"

    @property
    def blocked(self) -> bool:
        return self.decision == "block"

    @property
    def codes(self) -> List[str]:
        return [f.code for f in self.findings]

    def raise_if_blocked(self) -> "Decision":
        """Raise ``InputBlocked`` if this input must not reach the model; otherwise return self."""
        if self.blocked:
            raise InputBlocked(self)
        return self

    def matches(self, content: str, key: Optional[str] = None) -> bool:
        """True if ``content`` is exactly the input this record covers.

        Keyed fingerprints need your tenant key: prefer ``ehri.verify_content(decision, content)``.
        """
        return bool(self.record) and fingerprint_matches(self.record.fingerprint, content, key)

    @classmethod
    def _parse(cls, data: Dict[str, Any]) -> "Decision":
        return cls(
            decision=data["decision"],
            trust_tag=data["trust_tag"],
            findings=[_from_dict(Finding, f) for f in data.get("findings", [])],
            session_id=data["session_id"],
            evaluation_id=data.get("evaluation_id"),
            source=_from_dict(SourceInfo, data["source"]) if data.get("source") else None,
            record=_from_dict(RecordRef, data["record"]) if data.get("record") else None,
            engine_version=data.get("engine_version"),
            latency_ms=data.get("latency_ms"),
            policy_version=data.get("policy_version"),
        )

    @classmethod
    def _fail_closed(cls, session_id: str, identifier: str, error: EhriError) -> "Decision":
        return cls(
            decision="block",
            trust_tag="unverified",
            findings=[],
            session_id=session_id,
            source=SourceInfo(identifier=identifier, registered=False, trust_level="unverified"),
            degraded=True,
            error=error,
        )


@dataclass(frozen=True)
class Session:
    """A governed run of one agent. Evaluate every input the agent reads through it."""

    session_id: str
    agent_id: str
    started_at: str
    model: Optional[str] = None
    purpose: Optional[str] = None
    _client: Any = field(default=None, compare=False, repr=False)

    @property
    def id(self) -> str:
        return self.session_id

    def evaluate(self, *, source: str, content: str, content_type: str = "text") -> Any:
        """Inspect, record, and return a decision for one input. Returns a coroutine on ``AsyncEhri``."""
        return self._client.evaluate(self.session_id, source=source, content=content, content_type=content_type)

    def audit(self, *, verify: bool = False) -> Any:
        """All of this session's records, in chain order. Returns a coroutine on ``AsyncEhri``."""
        return self._client.audit.session(self.session_id, verify=verify)


@dataclass(frozen=True)
class AuditRecord:
    seq: int
    id: str
    session_id: str
    source_identifier: str
    content_length: int
    content_type: str
    trust_tag: str
    decision: str
    findings: List[Finding]
    engine_version: str
    created_at: str
    prev_hash: str
    record_hash: str
    source_id: Optional[str] = None
    content_fingerprint: Optional[str] = None
    fingerprint_alg: Optional[str] = None
    content_sha256: Optional[str] = None
    """Legacy field name; holds the same value as ``content_fingerprint``."""

    @property
    def fingerprint(self) -> Optional[str]:
        return self.content_fingerprint or self.content_sha256

    def matches(self, content: str, key: Optional[str] = None) -> bool:
        """True if ``content`` is exactly the input this record covers. Prefer ``ehri.verify_content``."""
        return fingerprint_matches(self.fingerprint, content, key)

    @classmethod
    def _parse(cls, data: Dict[str, Any]) -> "AuditRecord":
        d = dict(data)
        d["findings"] = [_from_dict(Finding, f) for f in d.get("findings", [])]
        return _from_dict(cls, d)


@dataclass(frozen=True)
class ChainVerification:
    valid: bool
    records_checked: int
    scope: str = "tenant"
    first_invalid_id: Optional[str] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class AuditPage:
    records: List[AuditRecord]
    next_after_seq: Optional[int] = None
    verification: Optional[ChainVerification] = None

    @classmethod
    def _parse(cls, data: Dict[str, Any]) -> "AuditPage":
        v = data.get("verification")
        return cls(
            records=[AuditRecord._parse(r) for r in data.get("records", [])],
            next_after_seq=data.get("next_after_seq"),
            verification=_from_dict(ChainVerification, v) if v else None,
        )


@dataclass(frozen=True)
class Source:
    id: str
    identifier: str
    name: str
    source_type: str
    trust_level: str
    phi_allowed: bool
    active: bool
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


@dataclass(frozen=True)
class ApiKey:
    """A key as listed by Ehri. Only the non-secret prefix is ever returned."""

    id: str
    key_prefix: str
    scope: str
    status: str
    current: bool
    rate_limit_per_minute: int
    label: Optional[str] = None
    created_at: Optional[str] = None
    last_used_at: Optional[str] = None
    expires_at: Optional[str] = None
    revoked_at: Optional[str] = None
    allowed_sources: Optional[List[str]] = None
    """Source identifiers this key may send; None means any."""


@dataclass(frozen=True)
class NewApiKey:
    """A freshly issued key. ``api_key`` is shown once: store it now."""

    api_key: str = field(repr=False)
    key_id: str
    key_prefix: str
    scope: str
    label: Optional[str] = None
    rate_limit_per_minute: Optional[int] = None
    allowed_sources: Optional[List[str]] = None
    previous_key: Optional[Dict[str, Any]] = None
    """On rotation: the retired key's id, status, and when it stops working."""


@dataclass(frozen=True)
class PolicyVersion:
    """One version of the tenant's decision policy. Version 0 means the defaults."""

    version: int
    policy: Dict[str, Any]
    engine_version: Optional[str] = None
    policy_hash: Optional[str] = None
    created_at: Optional[str] = None
    created_by_key_id: Optional[str] = None
    defaults: Optional[Dict[str, Any]] = None
    configurable_codes: Optional[List[str]] = None


@dataclass(frozen=True)
class RevokedKey:
    key_id: str
    status: str
    revoked_at: str
    revoked_own_key: bool = False


__all__ = [
    "ApiKey",
    "AuditPage",
    "AuditRecord",
    "ChainVerification",
    "Decision",
    "Finding",
    "NewApiKey",
    "PolicyVersion",
    "RateLimit",
    "RecordRef",
    "RevokedKey",
    "Session",
    "Source",
    "SourceInfo",
    "content_sha256",
    "fingerprint_matches",
]


@dataclass(frozen=True)
class ToolVerdict:
    """Ehri's view of one tool in an MCP server's tool list."""

    name: str
    definition_hash: str
    status: str
    """"approved", "pending" (new or changed, awaiting approval), "rejected" or "unregistered"."""
    changed: bool
    shadowing: bool
    findings: List[str]
    action: str
    """What an enforcing client does with the tool: "allow", "hold" or "remove"."""
    pin_id: Optional[str] = None


@dataclass(frozen=True)
class McpCheck:
    """Ehri's verdict on one MCP message. It was recorded before it was returned to you."""

    decision: Decision
    kind: str
    tools: Optional[List[ToolVerdict]] = None

    @property
    def blocked(self) -> bool:
        return self.decision.blocked

    @property
    def flagged(self) -> bool:
        return self.decision.flagged

    @classmethod
    def _parse(cls, data: Dict[str, Any]) -> "McpCheck":
        tools = data.get("tools")
        decision_data = dict(data)
        if "server" in decision_data and "source" not in decision_data:
            decision_data["source"] = decision_data["server"]
        return cls(
            decision=Decision._parse(decision_data),
            kind=data.get("kind", ""),
            tools=[_from_dict(ToolVerdict, t) for t in tools] if tools is not None else None,
        )
