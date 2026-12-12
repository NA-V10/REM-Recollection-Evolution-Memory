"""Stages 7-9: forget, associate, validate."""

import math
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select

from rem_engine.core.enums import (
    ChangeType,
    EvidenceStance,
    MemoryState,
    MemoryType,
    Outcome,
    RelationType,
)
from rem_engine.core.models import Entity, Experience, Memory, MemoryEntity, MemoryEvidence
from rem_engine.governance.safety import looks_like_injection
from rem_engine.memory.service import NewLink
from rem_engine.memory.text import content_words, is_near_duplicate, sentences
from rem_engine.sleep.context import CycleContext
from rem_engine.sleep.plan import ArchiveKind, ArchiveOp, EvidenceOp

_ALL = list(MemoryType)
_COMMON_ENTITY = 20


# 7. Forgetting


async def forget(ctx: CycleContext) -> dict[str, Any]:
    """Choose memories to archive. Archiving is reversible and never touches protected memories."""
    _drop_beaten_rivals(ctx)
    if ctx.config.forgetting.enabled:
        await _expire(ctx)
        await _merge_duplicates(ctx)
        await _retire_outdated_episodes(ctx)
        await _fade(ctx)
    return dict(Counter(a.kind.value for a in ctx.plan.archives))


def _archive(ctx: CycleContext, m: Memory, kind: ArchiveKind, reason: str, retention: float = 0) -> bool:
    kept_by_person = "restored_at" in m.meta and kind is not ArchiveKind.EXPIRED
    if m.protected or kept_by_person or m.id in ctx.plan.archived_ids():
        return False
    ctx.plan.archives.append(
        ArchiveOp(memory_id=m.id, expected_version=m.version, kind=kind, reason=reason, retention=retention)
    )
    return True


def _drop_beaten_rivals(ctx: CycleContext) -> None:
    """Archive claims that lost a conflict. A rival that was never stored simply is not created."""
    for belief in ctx.beliefs.values():
        if belief.superseded_by is None or belief.original is None:
            continue
        if _archive(ctx, belief.original, ArchiveKind.SUPERSEDED, "Lost a conflict during reconsolidation"):
            ctx.plan.link(
                NewLink(
                    source_id=belief.superseded_by,
                    target_id=belief.id,
                    type=RelationType.SUPERSEDES,
                    basis="reconsolidation",
                )
            )


async def _expire(ctx: CycleContext) -> None:
    rows = await ctx.db.scalars(
        select(Memory).where(
            Memory.agent_id == ctx.agent.id,
            Memory.state != MemoryState.ARCHIVED,
            Memory.expires_at <= ctx.now,
        )
    )
    for m in rows:
        _archive(ctx, m, ArchiveKind.EXPIRED, f"Expired at {m.expires_at}")


async def _merge_duplicates(ctx: CycleContext) -> None:
    """Keep the newest of near-identical episodes; it inherits the evidence of the others."""
    threshold = ctx.config.consolidation.duplicate_similarity
    by_experience = await ctx.episodes_for([x.id for x in ctx.experiences])
    episodes = {m.id: m for group in by_experience.values() for m in group}
    newest_first = sorted(
        episodes.values(), key=lambda m: (m.observed_at, m.created_at, str(m.id)), reverse=True
    )
    vectors = await _stored_vectors(ctx, episodes)
    found = await ctx.neighbours(list(vectors.values()), [MemoryType.EPISODIC], 10, exclude=list(vectors))
    close = {
        i: [n for n in near if n.similarity >= threshold] for i, near in zip(vectors, found, strict=True)
    }
    others = {
        m.id: m
        for m in await ctx.db.scalars(
            select(Memory).where(Memory.id.in_({n.memory_id for near in close.values() for n in near}))
        )
    }
    inherited: dict[uuid.UUID, list[uuid.UUID]] = {}
    for keeper in newest_first:
        if keeper.id in ctx.plan.archived_ids():
            continue
        for n in close.get(keeper.id, []):
            other = others[n.memory_id]
            if (other.observed_at, other.created_at) > (keeper.observed_at, keeper.created_at):
                continue
            if not is_near_duplicate(keeper.content, other.content, n.similarity, threshold):
                continue
            if _archive(ctx, other, ArchiveKind.DUPLICATE, f"Duplicate of {keeper.id}"):
                inherited.setdefault(keeper.id, []).append(other.id)
                ctx.plan.link(
                    NewLink(
                        source_id=keeper.id,
                        target_id=other.id,
                        type=RelationType.SUPERSEDES,
                        weight=min(1.0, max(0.0, n.similarity)),
                        basis="duplicate",
                    )
                )
    for keeper_id, duplicates in inherited.items():
        ids = await _supporting_experiences(ctx, duplicates)
        if ids:
            ctx.plan.evidence.append(
                EvidenceOp(memory_id=keeper_id, experience_ids=ids, stance=EvidenceStance.SUPPORTS)
            )


async def _stored_vectors(ctx: CycleContext, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[float]]:
    rows = await ctx.db.execute(
        select(Memory.id, Memory.embedding).where(Memory.id.in_(list(ids)), Memory.embedding.is_not(None))
    )
    return {i: [float(x) for x in vector] for i, vector in rows}


async def _supporting_experiences(ctx: CycleContext, memory_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    rows = await ctx.db.scalars(
        select(MemoryEvidence.experience_id).where(
            MemoryEvidence.memory_id.in_(memory_ids), MemoryEvidence.stance == EvidenceStance.SUPPORTS
        )
    )
    return sorted(set(rows), key=str)


async def _retire_outdated_episodes(ctx: CycleContext) -> None:
    """Archive episodes that say nothing except a value that this cycle replaced or that lost a conflict."""
    for belief in ctx.beliefs.values():
        original = belief.original
        if original is None or belief.type is not MemoryType.SEMANTIC or not original.claim_value:
            continue
        if belief.superseded_by is not None:
            kept, stance = ctx.beliefs[belief.superseded_by], EvidenceStance.SUPPORTS
        elif belief.change is ChangeType.RECONSOLIDATED:
            kept, stance = belief, EvidenceStance.HISTORICAL
        else:
            continue
        if kept.claim_value == original.claim_value:
            continue
        outdated = [r.experience_id for r in belief.refs(stance)]
        for episodes in (await ctx.episodes_for(outdated)).values():
            for m in episodes:
                if len(sentences(m.content)) == 1 and original.claim_value in m.content.lower():
                    reason = f"States a value replaced in memory {kept.id}"
                    _archive(ctx, m, ArchiveKind.SUPERSEDED, reason)


async def _fade(ctx: CycleContext) -> None:
    """Archive consolidated episodes whose decayed value fell below the retention threshold."""
    policy = ctx.config.forgetting
    age_hours = (
        func.extract("epoch", ctx.now - func.coalesce(Memory.last_accessed_at, Memory.observed_at)) / 3600
    )
    retention = Memory.importance * Memory.confidence * func.exp(-policy.decay_lambda * age_hours)
    pending = (
        select(MemoryEvidence.memory_id)
        .join(Experience, Experience.id == MemoryEvidence.experience_id)
        .where(MemoryEvidence.memory_id == Memory.id, Experience.consolidated_at.is_(None))
        .exists()
    )
    active = await ctx.db.scalar(
        select(func.count()).where(Memory.agent_id == ctx.agent.id, Memory.state != MemoryState.ARCHIVED)
    )
    allowance = math.ceil((active or 0) * policy.max_archive_fraction)
    rows = (
        await ctx.db.execute(
            select(Memory, retention)
            .where(
                Memory.agent_id == ctx.agent.id,
                Memory.type == MemoryType.EPISODIC,
                Memory.state != MemoryState.ARCHIVED,
                Memory.protected.is_(False),
                Memory.conflicted.is_(False),
                age_hours > policy.grace_hours,
                retention < policy.retention_threshold,
                ~pending,
            )
            .order_by(retention)
            .limit(allowance + 1)
        )
    ).all()
    for m, value in rows[:allowance]:
        _archive(ctx, m, ArchiveKind.LOW_VALUE, f"Retention {value:.3f} is below threshold", float(value))
    if len(rows) > allowance:
        ctx.plan.warnings.append(f"Archival cap reached ({allowance}); more low-value memories are waiting")


# 8. Association


async def associate(ctx: CycleContext) -> dict[str, Any]:
    if not ctx.config.association.enabled:
        return {}
    by_experience = await ctx.episodes_for(
        {i for b in ctx.beliefs.values() for i in b.new_evidence} | {x.id for x in ctx.experiences}
    )
    _link_provenance(ctx, by_experience)
    _link_recoveries(ctx, by_experience)
    _link_causes(ctx, by_experience)
    await _link_similar(ctx)
    await _link_shared_entities(ctx)
    gone = ctx.plan.archived_ids()
    keep = {RelationType.SUPERSEDES, RelationType.DERIVED_FROM}
    ctx.plan.links = [x for x in ctx.plan.links if x.type in keep or not {x.source_id, x.target_id} & gone]
    return dict(Counter(x.type.value for x in ctx.plan.links))


def _link_provenance(ctx: CycleContext, by_experience: dict[uuid.UUID, list[Memory]]) -> None:
    for belief in ctx.beliefs.values():
        if belief.superseded_by is not None:
            continue
        for ref in belief.refs(EvidenceStance.SUPPORTS):
            for episode in by_experience.get(ref.experience_id, []):
                if belief.original is None:
                    link = (belief.id, episode.id, RelationType.DERIVED_FROM)
                elif ref.experience_id in belief.new_evidence:
                    link = (episode.id, belief.id, RelationType.SUPPORTS)
                else:
                    continue
                ctx.plan.link(NewLink(source_id=link[0], target_id=link[1], type=link[2], basis="evidence"))


def _link_recoveries(ctx: CycleContext, by_experience: dict[uuid.UUID, list[Memory]]) -> None:
    """Connect a failure to the success that followed it. This is sequence, not causation."""
    last_failure: dict[tuple[uuid.UUID, str], Experience] = {}
    for x in ctx.experiences:
        if not x.task:
            continue
        key = (x.session_id, x.task)
        if x.outcome is Outcome.FAILURE:
            last_failure[key] = x
        elif x.outcome is Outcome.SUCCESS and key in last_failure:
            for a in by_experience.get(last_failure.pop(key).id, []):
                for b in by_experience.get(x.id, []):
                    if a.id == b.id:
                        continue
                    ctx.plan.link(
                        NewLink(
                            source_id=b.id,
                            target_id=a.id,
                            type=RelationType.RELATED_TO,
                            weight=0.8,
                            basis="temporal: success after failure in one session",
                        )
                    )


def _link_causes(ctx: CycleContext, by_experience: dict[uuid.UUID, list[Memory]]) -> None:
    for reflection in ctx.reflection.reflections:
        for cause in reflection.causes:
            for effect in by_experience.get(cause.effect, []):
                for origin in by_experience.get(cause.cause, []):
                    if origin.id == effect.id:
                        continue  # merged duplicates can carry both events
                    ctx.plan.link(
                        NewLink(
                            source_id=effect.id,
                            target_id=origin.id,
                            type=RelationType.CAUSED_BY,
                            weight=0.5,
                            basis=f"model hypothesis: {cause.explanation}",
                            is_hypothesis=True,
                        )
                    )


async def _link_similar(ctx: CycleContext) -> None:
    policy = ctx.config.association
    gone = ctx.plan.archived_ids()
    created = [c.memory_id for c in ctx.plan.creates if c.memory_id in ctx.plan.vectors]
    targets = {i: ctx.plan.vectors[i] for i in created}
    targets |= await _stored_vectors(ctx, set(ctx.episodes) - gone)
    found = await ctx.neighbours(
        list(targets.values()), _ALL, policy.max_links_per_memory, exclude=list(targets)
    )
    for memory_id, near in zip(targets, found, strict=True):
        for n in near:
            if n.similarity >= policy.similarity_threshold and n.memory_id not in gone:
                a, b = sorted((memory_id, n.memory_id), key=str)  # symmetric: store one direction
                ctx.plan.link(
                    NewLink(
                        source_id=a,
                        target_id=b,
                        type=RelationType.SIMILAR_TO,
                        weight=min(1.0, n.similarity),
                        basis="embedding similarity",
                    )
                )


async def _link_shared_entities(ctx: CycleContext) -> None:
    """Link new knowledge to stored knowledge that names the same, uncommon, entity."""
    names = {n.lower() for c in ctx.plan.creates for n in c.memory.entities}
    if not names:
        return
    rows = await ctx.db.execute(
        select(Entity.name, Memory.id)
        .join(MemoryEntity, MemoryEntity.entity_id == Entity.id)
        .join(Memory, Memory.id == MemoryEntity.memory_id)
        .where(
            Entity.agent_id == ctx.agent.id,
            Entity.name.in_(names),
            Memory.state != MemoryState.ARCHIVED,
            Memory.type != MemoryType.EPISODIC,
        )
    )
    members: dict[str, set[uuid.UUID]] = {}
    for name, memory_id in rows:
        members.setdefault(name, set()).add(memory_id)
    for create in ctx.plan.creates:
        for name in create.memory.entities:
            members.setdefault(name.lower(), set()).add(create.memory_id)
    for create in ctx.plan.creates:
        shared: dict[uuid.UUID, list[str]] = {}
        for name in create.memory.entities:
            if 1 < len(members[name.lower()]) <= _COMMON_ENTITY:
                for other in members[name.lower()] - {create.memory_id}:
                    shared.setdefault(other, []).append(name)
        ranked = sorted(shared.items(), key=lambda kv: (-len(kv[1]), str(kv[0])))
        for other, common in ranked[: ctx.config.association.max_links_per_memory]:
            a, b = sorted((create.memory_id, other), key=str)
            ctx.plan.link(
                NewLink(
                    source_id=a,
                    target_id=b,
                    type=RelationType.RELATED_TO,
                    weight=min(1.0, 0.4 + 0.2 * len(common)),
                    basis=f"shared entities: {', '.join(common[:5])}",
                )
            )


# 9. Validation


async def validate(ctx: CycleContext) -> dict[str, Any]:
    """Remove every operation that must not reach the database, and say why."""
    plan = ctx.plan
    cited = {i for c in plan.creates for i in c.evidence} | {
        i for e in plan.evidence for i in e.experience_ids
    }
    cited |= {i for p in plan.proposals for i in p.evidence_ids}
    known = set(
        await ctx.db.scalars(
            select(Experience.id).where(Experience.id.in_(cited), Experience.agent_id == ctx.agent.id)
        )
    )
    touched = {r.memory_id for r in plan.revisions} | {a.memory_id for a in plan.archives}
    touched |= {e.memory_id for e in plan.evidence} | {p.memory_id for p in plan.proposals}
    touched |= {i for x in plan.links for i in (x.source_id, x.target_id)} | set(plan.vectors)
    stored = {
        m.id: m
        for m in await ctx.db.scalars(
            select(Memory).where(Memory.id.in_(touched), Memory.agent_id == ctx.agent.id)
        )
    }
    derived = await ctx.db.execute(
        select(Memory.content).where(
            Memory.agent_id == ctx.agent.id,
            Memory.type != MemoryType.EPISODIC,
            Memory.state != MemoryState.ARCHIVED,
            func.lower(Memory.content).in_([c.memory.content.lower() for c in plan.creates]),
        )
    )
    existing_text = {tuple(content_words(content)) for (content,) in derived}

    creates = []
    for c in plan.creates:
        words = tuple(content_words(c.memory.content))
        problem = None
        if not set(c.evidence) <= known:
            problem = "cites unknown experiences"
        elif c.memory.confidence < ctx.config.consolidation.min_confidence:
            problem = "is below the confidence threshold"
        elif len(set(words)) < 2 or not re.search(r"[A-Za-z]", c.memory.content):
            problem = "is too vague to be useful"
        elif looks_like_injection(c.memory.content):
            problem = "looks like a prompt injection"
        elif words in existing_text:
            problem = "duplicates an existing memory"
        if problem:
            plan.rejected.append(f"Not created, {problem}: {c.memory.content[:120]}")
        else:
            existing_text.add(words)
            creates.append(c)
    plan.creates = creates

    safe_revisions = []
    for r in plan.revisions:
        target = stored.get(r.memory_id)
        if target is None:
            plan.rejected.append(f"Revision of unknown memory {r.memory_id}")
        elif target.protected and "content" in r.values:
            plan.rejected.append(f"Rewrite of protected memory {r.memory_id}")
        else:
            safe_revisions.append(r)
    plan.revisions = safe_revisions

    safe_archives = []
    for a in plan.archives:
        target = stored.get(a.memory_id)
        if target is None or target.protected:
            plan.rejected.append(f"Archival of protected or unknown memory {a.memory_id}")
        else:
            safe_archives.append(a)
    plan.archives = safe_archives

    live = {c.memory_id for c in plan.creates} | set(stored)
    plan.evidence = [e for e in plan.evidence if e.memory_id in live and set(e.experience_ids) <= known]
    plan.links = [x for x in plan.links if {x.source_id, x.target_id} <= live]
    plan.proposals = [p for p in plan.proposals if p.memory_id in stored and set(p.evidence_ids) <= known]
    plan.vectors = {i: v for i, v in plan.vectors.items() if i in live}
    return {"rejected": len(plan.rejected), "warnings": len(plan.warnings)}
