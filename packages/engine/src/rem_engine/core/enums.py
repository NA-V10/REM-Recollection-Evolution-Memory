from enum import StrEnum


class EventType(StrEnum):
    USER_MESSAGE = "user_message"
    AGENT_RESPONSE = "agent_response"
    TOOL_CALL = "tool_call"
    TOOL_OUTPUT = "tool_output"
    DECISION = "decision"
    TRAJECTORY = "trajectory"
    TASK_OUTCOME = "task_outcome"
    FEEDBACK = "feedback"
    OBSERVATION = "observation"


class Outcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"


class MemoryType(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"


class MemoryState(StrEnum):
    PROVISIONAL = "provisional"
    DEVELOPING = "developing"
    STABLE = "stable"
    ARCHIVED = "archived"


class RelationType(StrEnum):
    """Associative memory is the set of these typed edges."""

    SIMILAR_TO = "similar_to"
    CAUSED_BY = "caused_by"
    CONTRADICTS = "contradicts"
    DERIVED_FROM = "derived_from"
    SUPPORTS = "supports"
    SUPERSEDES = "supersedes"
    RELATED_TO = "related_to"


class EvidenceStance(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    HISTORICAL = "historical"  # supported an earlier version of the memory


class ChangeType(StrEnum):
    CREATED = "created"
    EDITED = "edited"
    MATURED = "matured"
    RECONSOLIDATED = "reconsolidated"
    CONFLICT_FLAGGED = "conflict_flagged"
    ARCHIVED = "archived"
    RESTORED = "restored"


class CycleStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SleepTrigger(StrEnum):
    MANUAL = "manual"
    IDLE = "idle"
    THRESHOLD = "threshold"
    SCHEDULE = "schedule"
    LIFECYCLE = "lifecycle"


class JobType(StrEnum):
    SLEEP = "sleep"
    EVALUATION = "evaluation"


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Role(StrEnum):
    ADMIN = "admin"
    AGENT = "agent"
    VIEWER = "viewer"


class RetrievalStrategy(StrEnum):
    DENSE = "dense"
    BM25 = "bm25"
    HYBRID = "hybrid"
