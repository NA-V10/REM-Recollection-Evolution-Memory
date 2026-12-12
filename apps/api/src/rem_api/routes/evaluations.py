"""REM Bench runs."""

import uuid
from typing import Literal

from fastapi import APIRouter, Response, status
from sqlalchemy import select

from rem_api.deps import Admin, Db, PrincipalDep, StateDep
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import EvaluationDetail, EvaluationOut
from rem_engine.core.errors import NotFoundError, PermissionDeniedError
from rem_engine.core.models import Evaluation
from rem_engine.evaluation.configurations import CONFIGURATIONS
from rem_engine.evaluation.service import EvaluationConfig, load_results, request_evaluation, to_csv
from rem_engine.governance.auth import Principal

router = APIRouter(prefix="/evaluations", tags=["evaluation"])


def _tenant_wide(principal: Principal) -> None:
    if principal.agent_id:
        raise PermissionDeniedError("Evaluations need a key that is not bound to one agent")


async def _find(db: Db, principal: Principal, evaluation_id: uuid.UUID) -> Evaluation:
    _tenant_wide(principal)
    evaluation = await db.scalar(
        select(Evaluation).where(Evaluation.id == evaluation_id, Evaluation.tenant_id == principal.tenant_id)
    )
    if evaluation is None:
        raise NotFoundError("Evaluation not found")
    return evaluation


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def run_evaluation(body: EvaluationConfig, db: Db, state: StateDep, principal: Admin) -> EvaluationOut:
    """Queue a benchmark. It runs on the worker in a temporary tenant and never touches agent data."""
    _tenant_wide(principal)
    return EvaluationOut.model_validate(await request_evaluation(db, state.clock, principal.tenant_id, body))


@router.get("/configurations")
async def list_configurations(_: PrincipalDep) -> dict[str, str]:
    return {name: c.description for name, c in CONFIGURATIONS.items()}


@router.get("")
async def list_evaluations(
    db: Db, principal: PrincipalDep, limit: Limit = 50, cursor: Cursor = None
) -> Page[EvaluationOut]:
    _tenant_wide(principal)
    query = select(Evaluation).where(Evaluation.tenant_id == principal.tenant_id)
    rows, following = await paginate(db, query, Evaluation.created_at, Evaluation.id, limit, cursor)
    return Page(items=[EvaluationOut.model_validate(x) for x in rows], next_cursor=following)


@router.get("/{evaluation_id}")
async def read_evaluation(evaluation_id: uuid.UUID, db: Db, principal: PrincipalDep) -> EvaluationDetail:
    evaluation = await _find(db, principal, evaluation_id)
    return EvaluationDetail(
        **EvaluationOut.model_validate(evaluation).model_dump(), results=await load_results(db, evaluation_id)
    )


@router.get("/{evaluation_id}/export")
async def export_evaluation(
    evaluation_id: uuid.UUID, db: Db, principal: PrincipalDep, format: Literal["json", "csv"] = "json"
) -> Response:
    detail = await read_evaluation(evaluation_id, db, principal)
    body = to_csv(detail.results) if format == "csv" else detail.model_dump_json(indent=1)
    media = "text/csv" if format == "csv" else "application/json"
    name = f"rem-bench-{evaluation_id}.{format}"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
