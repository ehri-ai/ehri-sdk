"""Ehri: pre-decision input governance for AI agents.

Every input your agent reads is inspected, recorded, then acted on, in that order.

    from ehri import Ehri

    ehri = Ehri()  # reads EHRI_API_KEY
    session = ehri.sessions.start("prior-auth-agent", model="gpt-4o")
    decision = session.evaluate(source="patient-portal", content=message)
    decision.raise_if_blocked()

Copyright 2026 Elevare Health AI Inc. Licensed under the Apache License, Version 2.0.
"""

from ._client import DEFAULT_BASE_URL, AsyncEhri, Ehri
from ._errors import (
    AuthenticationError,
    BadRequestError,
    ConflictError,
    EhriConnectionError,
    EhriError,
    InputBlocked,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServiceUnavailableError,
)
from ._models import (
    ApiKey,
    AuditPage,
    AuditRecord,
    ChainVerification,
    Decision,
    Finding,
    NewApiKey,
    PolicyVersion,
    RateLimit,
    RecordRef,
    RevokedKey,
    Session,
    Source,
    SourceInfo,
    content_sha256,
    fingerprint_matches,
)
from ._version import __version__

__all__ = [
    "DEFAULT_BASE_URL",
    "ApiKey",
    "AsyncEhri",
    "AuditPage",
    "AuditRecord",
    "AuthenticationError",
    "BadRequestError",
    "ChainVerification",
    "ConflictError",
    "Decision",
    "Ehri",
    "EhriConnectionError",
    "EhriError",
    "Finding",
    "InputBlocked",
    "NewApiKey",
    "NotFoundError",
    "PolicyVersion",
    "PermissionDeniedError",
    "RateLimit",
    "RateLimitError",
    "RecordRef",
    "RevokedKey",
    "ServiceUnavailableError",
    "Session",
    "Source",
    "SourceInfo",
    "__version__",
    "content_sha256",
    "fingerprint_matches",
]
