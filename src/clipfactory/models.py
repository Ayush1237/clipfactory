"""Frozen status names and constants. Add values, never rename."""
from enum import Enum


class SourceStatus(str, Enum):
    NEW = "new"
    APPROVED = "approved"
    REJECTED = "rejected"
    DOWNLOADED = "downloaded"
    TRANSCRIBED = "transcribed"
    MINED = "mined"
    FAILED = "failed"


class ClipStatus(str, Enum):
    PROPOSED = "proposed"
    RENDERED = "rendered"
    FAILED = "failed"
    REJECTED = "rejected"


class RenderStatus(str, Enum):
    PENDING = "pending"
    RENDERED = "rendered"
    QA_PASSED = "qa_passed"
    QA_FAILED = "qa_failed"
    AWAITING_APPROVAL = "awaiting_approval"
    SCHEDULED = "scheduled"
    POSTED = "posted"
    FAILED = "failed"
    REJECTED = "rejected"  # you tapped ❌ (self-heal never retries these)


class PostStatus(str, Enum):
    QUEUED = "queued"
    POSTING = "posting"
    POSTED = "posted"
    FAILED = "failed"
    SKIPPED = "skipped"
    STAGED = "staged"      # uploaded to Instagram ahead of time; a cloud timer publishes it at its slot


RIGHTS_BASIS = {"own", "permission", "clipping_campaign", "cc_by"}
MANUAL_PRIORITY = 10
