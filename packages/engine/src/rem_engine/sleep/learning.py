"""Stages 1-6: select, replay, reflect, consolidate, reconsolidate, mature.

None of them writes to memory tables. They build beliefs, and ``mature`` compiles those into the plan.
"""

import hashlib
import math
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import or_, select

from rem_engine.core.enums import ChangeType, EvidenceStance, MemoryState, MemoryType, Outcome, RelationType
from rem_engine.core.errors import ProviderError
from rem_engine.core.models import Experience, Memory
from rem_engine.memory.service import NewLink
from rem_engine.memory.text import extract_entities, is_near_duplicate, words
from rem_engine.sleep.belief import Belief
from rem_engine.sleep.context import Conflict, CycleContext, TaskPattern
from rem_engine.sleep.plan import EvidenceRef, ProposalOp
from rem_engine.sleep.reflection import KnownMemory, Lesson, ReflectionResult

_DERIVED = [MemoryType.SEMANTIC, MemoryType.PROCEDURAL]
_RECENT_SESSIONS = 5
_RECENCY_DISCOUNT = 0.6
_BACKFILL_LIMIT = 500
# Words a sentence needs to report outcomes. Words that add meaning, such as "before", "only" or "not", are
# missing on purpose.
_OUTCOME_WORDS = frozenset(
    """a an and are as at avoid avoided be been but by did do does during fail failed fails failing failure
    for from had has have in is it its of on or succeed succeeded succeeds success successful successfully
    that the these this to tried trying use used using was were which while with work worked working works
    approach approaches attempt attempts method methods option options task tasks user agent
    recent session sessions""".split()
)

SUPPORTS, CONTRADICTS, HISTORICAL = (
    EvidenceStance.SUPPORTS,
    EvidenceStance.CONTRADICTS,
    EvidenceStance.HISTORICAL,
)


# 1. Selection


async def select_experiences(ctx: CycleContext) -> dict[str, Any]:
    """Pick the pending experiences most worth consolidating."""
    limit = ctx.config.sleep.max_experiences
    pool = (
        await ctx.db.scalars(
            select(Experience)
            .where(
                Experience.agent_id == ctx.agent.id,
                Experience.consolidated_at.is_(None),
                Experience.suspicious.is_(False),
            )
            .order_by(Experience.occurred_at.desc())
            .limit(limit * 5)
        )
    ).all()
    repeats = Counter((x.task, x.approach, x.content.lower()) for x in pool)
    overlap = await _overlap_with_knowledge(ctx, pool) if len(pool) > limit else {}

    def score(x: Experience) -> float:
        hours: float = max(0.0, (ctx.now - x.occurred_at).total_seconds() / 3600)
        repetition = 1 - 1 / repeats[(x.task, x.approach, x.content.lower())]
        return (
            0.35 * x.importance
            + 0.2 * math.exp2(-hours / 168)
            + 0.15 * (x.outcome is not None)
            + 0.15 * repetition
            + 0.15 * (1 - overlap.get(x.id, 0.0))
        )

    ranked = sorted(pool, key=lambda x: (-score(x), x.occurred_at, x.content))[:limit]
    ctx.selection_scores = {x.id: round(score(x), 4) for x in ranked}
    ctx.experiences = sorted(ranked, key=lambda x: (x.occurred_at, x.created_at, x.content))
    backfilled = await _backfill_vectors(ctx)
    return {"pending": len(pool), "selected": len(ranked), "vectors_backfilled": backfilled}


async def _overlap_with_knowledge(ctx: CycleContext, pool: Any) -> dict[uuid.UUID, float]:
    vectors = await ctx.embedder.embed([x.content for x in pool])
    result = {}
    for x, vector in zip(pool, vectors, strict=True):
        near = await ctx.neighbours(vector, _DERIVED, 1)
        result[x.id] = max(0.0, near[0].similarity) if near else 0.0
    return result


async def _backfill_vectors(ctx: CycleContext) -> int:
    """Embed memories stored while the provider was down, or under an older embedding model."""
    rows = (
        await ctx.db.execute(
            select(Memory.id, Memory.content)
            .where(
                Memory.agent_id == ctx.agent.id,
                Memory.state != MemoryState.ARCHIVED,
                or_(Memory.embedding_model.is_(None), Memory.embedding_model != ctx.embedder.name),
            )
            .limit(_BACKFILL_LIMIT)
        )
    ).all()
    if rows:
        vectors = await ctx.embedder.embed([content for _, content in rows])
        ctx.plan.vectors |= {i: v for (i, _), v in zip(rows, vectors, strict=True)}
    return len(rows)


# 2. Replay


async def replay(ctx: CycleContext) -> dict[str, Any]:
    """Revisit every recorded attempt at the selected tasks, not only the new ones."""
    tasks = {x.task for x in ctx.experiences if x.task and x.approach and x.outcome}
    if tasks:
        attempts = await ctx.db.scalars(
            select(Experience)
            .where(
                Experience.agent_id == ctx.agent.id,
                Experience.task.in_(tasks),
                Experience.approach.is_not(None),
                Experience.outcome.in_([Outcome.SUCCESS, Outcome.FAILURE]),
                Experience.suspicious.is_(False),
            )
            .order_by(Experience.occurred_at.desc())
            .limit(5000)
        )
        patterns: dict[str, TaskPattern] = {}
        for x in attempts:
            pattern = patterns.setdefault(x.task or "", TaskPattern(x.task or ""))
            group = pattern.successes if x.outcome is Outcome.SUCCESS else pattern.failures
            group.setdefault(x.approach or "", []).append(ctx.ref(x))
        ctx.patterns = [patterns[t] for t in sorted(patterns)]
    repeated = [f"{p.task}: {a}" for p in ctx.patterns for a in sorted(p.approaches()) if p.tally(a)[1] >= 2]
    mixed = [f"{p.task}: {a}" for p in ctx.patterns for a in sorted(p.approaches()) if all(p.tally(a))]
    return {"task_patterns": len(ctx.patterns), "repeated_failures": repeated, "mixed_outcomes": mixed}


# 3. Reflection


async def reflect(ctx: CycleContext) -> dict[str, Any]:
    """Run the reflector, or reuse the answer an earlier attempt already paid for."""
    digest = hashlib.sha256("".join(str(x.id) for x in ctx.experiences).encode()).hexdigest()
    key = f"{ctx.reflector.name}:{digest}"
    reused = bool(ctx.checkpoint and ctx.checkpoint.get("key") == key)
    if reused and ctx.checkpoint:
        ctx.reflection = ReflectionResult.model_validate(ctx.checkpoint["result"])
    elif ctx.experiences:
        known = await _known_memories(ctx)
        ctx.reflection = await ctx.reflector.reflect(ctx.experiences, known)
        ctx.checkpoint = {"key": key, "result": ctx.reflection.model_dump(mode="json")}
    ctx.plan.warnings += ctx.reflection.warnings
    return {
        "reflector": ctx.reflector.name,
        "reused_checkpoint": reused,
        "lessons": sum(len(r.lessons) for r in ctx.reflection.reflections),
        "llm_calls": ctx.reflection.calls,
        "input_tokens": ctx.reflection.input_tokens,
        "output_tokens": ctx.reflection.output_tokens,
    }


async def _known_memories(ctx: CycleContext) -> list[KnownMemory]:
    if ctx.reflector.name == "rules":
        return []  # rules match claims by key and need no context
    query = " ".join(x.content[:200] for x in ctx.experiences[-20:])
    vector = (await ctx.embedder.embed([query]))[0]
    near = [n.memory_id for n in await ctx.neighbours(vector, _DERIVED, 20)]
    rows = await ctx.db.scalars(select(Memory).where(Memory.id.in_(near)))
    return [KnownMemory(id=m.id, content=m.content, confidence=m.confidence) for m in rows]


# 4. Consolidation


async def consolidate(ctx: CycleContext) -> dict[str, Any]:
    """Turn patterns and lessons into beliefs. Disagreements are queued for reconsolidation."""
    lessons = [lesson for r in ctx.reflection.reflections for lesson in r.lessons]
    claims = [x for x in lessons if x.subject and x.value]
    await ctx.load_beliefs(
        keys={x.subject for x in claims if x.subject} | {_task_key(p.task) for p in ctx.patterns},
        ids=[i for x in lessons for i in x.contradicts],
    )
    for pattern in ctx.patterns:
        _learn_procedure(ctx, pattern)
    useful = [x for x in lessons if not _restates_outcomes(ctx, x)]
    restated = len(lessons) - len(useful)
    lessons, claims = useful, [x for x in useful if x.subject and x.value]
    for key in sorted({x.subject for x in claims if x.subject}):
        _learn_claims(ctx, key, [x for x in claims if x.subject == key])
    await _learn_statements(ctx, [x for x in lessons if not (x.subject and x.value)])
    created = [b for b in ctx.beliefs.values() if b.original is None]
    return {
        "new_semantic": sum(b.type is MemoryType.SEMANTIC for b in created),
        "new_procedural": sum(b.type is MemoryType.PROCEDURAL for b in created),
        "reinforced": sum(bool(b.original and b.new_evidence) for b in ctx.beliefs.values()),
        "conflicts_queued": len(ctx.conflicts),
        "restated_outcomes_dropped": restated,
    }


def _restates_outcomes(ctx: CycleContext, lesson: Lesson) -> bool:
    """Whether a lesson only says what a learned procedure already says.

    It must cite nothing but recorded outcomes, and use no word beyond their tasks, their approaches and
    ordinary reporting words. Anything else may be new information and is kept.
    """
    if lesson.kind == "preference":
        return False
    cited = set(lesson.evidence)
    known: set[str] = set()
    for pattern in ctx.patterns:
        if not ctx.active_beliefs(_task_key(pattern.task)):
            continue
        groups = [*pattern.successes.values(), *pattern.failures.values()]
        outcomes = {r.experience_id for refs in groups for r in refs}
        if cited & outcomes:
            cited -= outcomes
            known.update(w for text in (pattern.task, *pattern.approaches()) for w in words(text))
    said = {w for w in words(lesson.statement) if not w.isdigit()}  # counts are part of the report
    return not cited and said <= known | _OUTCOME_WORDS


def _task_key(task: str) -> str:
    return f"task:{task}"


def _new_belief(ctx: CycleContext, lesson: Lesson, refs: list[EvidenceRef], **extra: Any) -> Belief:
    type_ = MemoryType.PROCEDURAL if lesson.kind == "procedural" else MemoryType.SEMANTIC
    preference = lesson.kind == "preference"
    sources = [x.importance for x in ctx.experiences if x.id in set(lesson.evidence)]
    policy = ctx.config.governance
    belief = Belief(
        id=uuid.uuid4(),
        type=type_,
        content=lesson.statement,
        created_at=ctx.now,
        observed_at=max(r.occurred_at for r in refs),
        claim_key=lesson.subject,
        claim_value=lesson.value,
        importance=min(1.0, max(sources, default=0.5) + 0.1),
        protected=type_ in policy.protected_types or (preference and policy.protect_user_preferences),
        is_hypothesis=lesson.is_hypothesis,
        is_preference=preference,
        entities=set(lesson.entities) | set(extract_entities(lesson.statement)),
        seq=len(ctx.beliefs) + 1,
        **extra,
    )
    belief.add(refs, SUPPORTS)
    ctx.beliefs[belief.id] = belief
    return belief


def _learn_procedure(ctx: CycleContext, pattern: TaskPattern) -> None:
    """Summarise which approach works for a task, judged on each approach's recent sessions."""
    recent = {a: _recent(pattern, a) for a in sorted(pattern.approaches())}

    def rate(approach: str) -> float:
        """Success rate with newer sessions weighing more, because what works can change."""
        won, lost = recent[approach]
        dated = sorted([(r.occurred_at, True) for r in won] + [(r.occurred_at, False) for r in lost])
        weights = [(_RECENCY_DISCOUNT**i, ok) for i, (_, ok) in enumerate(reversed(dated))]
        return (sum(w for w, ok in weights if ok) + 1) / (sum(w for w, _ in weights) + 2)

    def last_success(approach: str) -> float:
        return max((r.occurred_at.timestamp() for r in recent[approach][0]), default=-math.inf)

    working = [a for a in recent if recent[a][0] and rate(a) >= 0.5]
    best = max(working, key=lambda a: (rate(a), last_success(a), a)) if working else None
    avoid = [a for a in recent if a != best and recent[a][1] and rate(a) < 0.5]
    if best is None and not avoid:
        return

    parts = []
    supports: list[EvidenceRef] = []
    against: list[EvidenceRef] = []
    if best is not None:
        won, lost = (len({r.session_id for r in refs}) for refs in recent[best])
        parts.append(f"use '{best}' (succeeded in {won} of {won + lost} recent sessions)")
        supports += recent[best][0]
        against += recent[best][1]
    for a in avoid:
        won, lost = (len({r.session_id for r in refs}) for refs in recent[a])
        parts.append(f"avoid '{a}' (failed in {lost} of {won + lost} recent sessions)")
        supports += recent[a][1]
    content = f"For task '{pattern.task}': " + "; ".join(parts) + "."

    key = _task_key(pattern.task)
    existing = ctx.active_beliefs(key)
    if not existing:
        lesson = Lesson(
            kind="procedural",
            statement=content,
            subject=key,
            value=best,
            evidence=[r.experience_id for r in supports],
            entities=[pattern.task, *recent],
        )
        belief = _new_belief(ctx, lesson, supports)
        belief.add(against, CONTRADICTS)
        belief.note(ChangeType.MATURED, "Learned from task outcomes")
        return

    belief = existing[0]
    if belief.protected:
        if best != belief.claim_value:
            _propose(ctx, belief, content, best, supports, "Recent outcomes favour another approach")
        return
    if best != belief.claim_value:
        belief.note(
            ChangeType.RECONSOLIDATED,
            f"Best approach changed from '{belief.claim_value}' to '{best}' after recent outcomes",
        )
        belief.claim_value = best
    belief.content = content
    current = {r.experience_id for r in supports + against}
    belief.add([r for r, _ in belief.evidence.values() if r.experience_id not in current], HISTORICAL)
    belief.add(supports, SUPPORTS)
    belief.add(against, CONTRADICTS)


def _recent(pattern: TaskPattern, approach: str) -> tuple[list[EvidenceRef], list[EvidenceRef]]:
    won, lost = pattern.successes.get(approach, []), pattern.failures.get(approach, [])
    sessions: dict[uuid.UUID, None] = {}
    for ref in sorted(won + lost, key=lambda r: r.occurred_at, reverse=True):
        sessions.setdefault(ref.session_id)
    window = set(list(sessions)[:_RECENT_SESSIONS])
    return [r for r in won if r.session_id in window], [r for r in lost if r.session_id in window]


def _learn_claims(ctx: CycleContext, key: str, lessons: list[Lesson]) -> None:
    """Walk one subject's observations in time order, grouping consecutive equal values."""
    dated = sorted(
        ((lesson, ctx.refs(lesson.evidence)) for lesson in lessons),
        key=lambda pair: (max(r.occurred_at for r in pair[1]), pair[0].is_update, pair[0].value or ""),
    )
    groups: list[tuple[Lesson, list[EvidenceRef]]] = []
    for lesson, refs in dated:
        last = groups[-1] if groups else None
        if last and (last[0].value, last[0].is_hypothesis) == (lesson.value, lesson.is_hypothesis):
            merged = last[0].model_copy(
                update={
                    "statement": lesson.statement,
                    "evidence": list(dict.fromkeys(last[0].evidence + lesson.evidence)),
                    "is_update": last[0].is_update or lesson.is_update,
                }
            )
            groups[-1] = (merged, last[1] + refs)
        else:
            groups.append((lesson, refs))

    contested = False
    for lesson, refs in groups:
        active = ctx.active_beliefs(key)
        if not active:
            _new_belief(ctx, lesson, refs)
        elif not contested and len(active) == 1 and _agrees(active[0], lesson):
            _support(active[0], lesson, refs)
        else:
            contested = True  # later groups depend on how this one is settled
            ctx.conflicts.append(Conflict([b.id for b in active], lesson, refs))


def _agrees(belief: Belief, lesson: Lesson) -> bool:
    return belief.claim_value == lesson.value


def _support(belief: Belief, lesson: Lesson, refs: list[EvidenceRef]) -> None:
    belief.add(refs, SUPPORTS)
    if belief.is_hypothesis and not lesson.is_hypothesis:
        belief.is_hypothesis = False
        belief.note(ChangeType.MATURED, "Hypothesis confirmed by direct observation")


async def _learn_statements(ctx: CycleContext, lessons: list[Lesson]) -> None:
    """Consolidate lessons that are not single facts, matching them by meaning."""
    if not lessons:
        return
    vectors = await ctx.embedder.embed([x.statement for x in lessons])
    fresh: list[tuple[uuid.UUID, list[float]]] = []
    threshold = ctx.config.consolidation.lesson_similarity
    for lesson, vector in zip(lessons, vectors, strict=True):
        refs = ctx.refs(lesson.evidence)
        near = {n.memory_id: n.similarity for n in await ctx.neighbours(vector, _DERIVED, 5)}
        near |= {i: math.sumprod(vector, other) for i, other in fresh}
        await ctx.load_beliefs(ids=[i for i, s in near.items() if s >= threshold])
        match = next(
            (
                ctx.beliefs[i]
                for i, s in sorted(near.items(), key=lambda kv: -kv[1])
                if i in ctx.beliefs
                and is_near_duplicate(ctx.beliefs[i].content, lesson.statement, s, threshold)
            ),
            None,
        )
        if match:
            _support(match, lesson, refs)
        elif rivals := [i for i in lesson.contradicts if i in ctx.beliefs]:
            ctx.conflicts.append(Conflict(rivals, lesson, refs))
        else:
            fresh.append((_new_belief(ctx, lesson, refs).id, vector))


# 5. Reconsolidation


async def reconsolidate(ctx: CycleContext) -> dict[str, Any]:
    """Settle each queued disagreement by the policy in ``docs/architecture/sleep-engine.md``."""
    outcomes: Counter[str] = Counter()
    for conflict in ctx.conflicts:
        outcomes[_settle(ctx, conflict)] += 1
    return dict(outcomes)


def _settle(ctx: CycleContext, conflict: Conflict) -> str:
    lesson, refs = conflict.lesson, conflict.refs
    if lesson.subject and lesson.value:
        active = ctx.active_beliefs(lesson.subject)
    else:
        active = [ctx.beliefs[i] for i in conflict.belief_ids if ctx.beliefs[i].superseded_by is None]
    same = next((b for b in active if lesson.value and _agrees(b, lesson)), None)

    if not ctx.config.reconsolidation.enabled:
        if same:
            _support(same, lesson, refs)
        else:
            _new_belief(ctx, lesson, refs)
        return "not_compared"
    if not active:
        _new_belief(ctx, lesson, refs)
        return "created"

    primary = active[0]
    if same is primary:
        _support(primary, lesson, refs)
        return "upheld" if _uphold(ctx, primary, active[1:], lesson, refs) else "reinforced"

    latest = max(r.occurred_at for r in refs)
    # At the same moment neither value is older: one experience can be read as stating both.
    if latest < primary.observed_at and not lesson.is_hypothesis:
        primary.oppose(refs, HISTORICAL)
        return "outdated"
    if lesson.is_hypothesis:
        # An unconfirmed report is worth keeping, but it does not weaken an observed fact.
        if same:
            _support(same, lesson, refs)
        else:
            rival = _new_belief(ctx, lesson, refs)
            _link_conflict(ctx, rival, primary)
        return "hypothesis_kept"

    rival_refs = refs + (same.refs(SUPPORTS) if same else [])
    sessions = {r.session_id for r in rival_refs if r.occurred_at > _last_support(primary)}
    if lesson.is_update:
        reason = "an explicit update"
    elif len(sessions) >= ctx.config.reconsolidation.supersede_sessions:
        reason = f"{len(sessions)} newer independent sessions"
    else:
        reason = ""

    if reason and primary.protected:
        _propose(ctx, primary, lesson.statement, lesson.value, rival_refs, f"Contradicted by {reason}")
        return "needs_approval"
    if reason:
        _rewrite(ctx, primary, lesson, rival_refs, reason)
        if same:
            same.superseded_by = primary.id
        return "revised"

    if same is None:
        same = _new_belief(ctx, lesson, refs, conflicted=True)
    else:
        _support(same, lesson, refs)
    same.conflicted = True
    _link_conflict(ctx, same, primary)
    primary.oppose(refs, CONTRADICTS)
    if not primary.conflicted:
        primary.conflicted = True
        primary.note(ChangeType.CONFLICT_FLAGGED, f"Conflicting evidence: {lesson.statement[:200]}")
    return "flagged"


def _last_support(belief: Belief) -> Any:
    return max((r.occurred_at for r in belief.refs(SUPPORTS)), default=belief.observed_at)


def _rewrite(ctx: CycleContext, belief: Belief, lesson: Lesson, refs: list[EvidenceRef], reason: str) -> None:
    """Give a belief a new value. What supported the old one stays attached as historical evidence."""
    before = belief.claim_value or belief.content[:80]
    belief.add([r for r, _ in belief.evidence.values()], HISTORICAL)
    belief.add(refs, SUPPORTS)
    belief.content, belief.claim_value = lesson.statement, lesson.value
    belief.conflicted = belief.is_hypothesis = False
    belief.note(
        ChangeType.RECONSOLIDATED,
        f"Changed from '{before}' to '{lesson.value or lesson.statement[:80]}': {reason}",
    )


def _uphold(
    ctx: CycleContext, primary: Belief, rivals: list[Belief], lesson: Lesson, refs: list[EvidenceRef]
) -> bool:
    """Close a conflict when an explicit update or enough sessions confirmed the original after the rival."""
    latest = max(r.occurred_at for r in refs)
    needed = ctx.config.reconsolidation.supersede_sessions
    beaten = [
        b
        for b in rivals
        if (lesson.is_update and latest > b.observed_at)
        or len(primary.sessions(SUPPORTS, after=b.observed_at)) >= needed
    ]
    for rival in beaten:
        rival.superseded_by = primary.id
    if beaten and len(beaten) == len(rivals) and primary.conflicted:
        primary.conflicted = False
        primary.note(
            ChangeType.RECONSOLIDATED, "Conflict resolved: later evidence confirmed the original value"
        )
        return True
    return False


def _link_conflict(ctx: CycleContext, rival: Belief, primary: Belief) -> None:
    ctx.plan.link(
        NewLink(
            source_id=rival.id,
            target_id=primary.id,
            type=RelationType.CONTRADICTS,
            basis="different value for the same subject",
            is_hypothesis=rival.is_hypothesis,
        )
    )


def _propose(
    ctx: CycleContext, belief: Belief, content: str, value: str | None, refs: list[EvidenceRef], reason: str
) -> None:
    ctx.plan.proposals.append(
        ProposalOp(
            memory_id=belief.id,
            proposed_content=content,
            proposed_claim_value=value,
            evidence_ids=sorted({r.experience_id for r in refs}, key=str),
            reason=reason,
        )
    )


# 6. Maturation


async def mature(ctx: CycleContext) -> dict[str, Any]:
    """Recompute confidence and state, then compile every belief into plan operations."""
    if ctx.config.maturation.enabled and ctx.config.maturation.min_stable_age_hours:
        await ctx.load_beliefs(immature=True)  # age alone may now allow promotion
    changes: Counter[str] = Counter()
    for belief in ctx.beliefs.values():
        if belief.superseded_by is not None:
            continue
        before = belief.state
        belief.mature(ctx.config.maturation, ctx.config.consolidation, ctx.now)
        if belief.original is not None and belief.state is not before:
            changes[f"{before}_to_{belief.state}"] += 1
        belief.compile(ctx.plan)
    changed = {c.memory_id: c.memory.content for c in ctx.plan.creates}
    changed |= {r.memory_id: r.values["content"] for r in ctx.plan.revisions if "content" in r.values}
    if changed:
        try:
            vectors = await ctx.embedder.embed(list(changed.values()))
        except ProviderError as exc:
            ctx.plan.warnings.append(f"New memories stored without vectors: {exc.message}")
        else:
            ctx.plan.vectors |= dict(zip(changed, vectors, strict=True))
    return dict(changes)
