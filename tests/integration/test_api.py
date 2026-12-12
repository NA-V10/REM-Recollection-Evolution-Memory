"""The HTTP contract: authentication, isolation, validation and the main flows."""

import uuid

import httpx
import pytest
from sqlalchemy import select

from rem_api.main import create_app
from rem_engine.core.config import Settings
from rem_engine.core.enums import JobType, Role
from rem_engine.core.models import ApiKey, Tenant
from rem_engine.governance.auth import create_api_key
from rem_engine.sleep.worker import Worker

ADMIN_KEY = "test-admin-key-0123456789"


@pytest.fixture(scope="module")
async def app(database):
    settings = Settings(
        _env_file=None, database_url=database, bootstrap_api_key=ADMIN_KEY, max_request_bytes=100_000
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


def client_for(app, key: str | None, agent: str | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://rem.test/api/v1",
        headers={"Authorization": f"Bearer {key}"} if key else {},
        params={"agent_id": agent} if agent else {},
    )


@pytest.fixture
async def api(app):
    async with client_for(app, ADMIN_KEY, f"agent-{uuid.uuid4().hex[:8]}") as client:
        yield client


async def issue(api, **body) -> str:
    response = await api.post("/api-keys", json={"name": "k", **body})
    assert response.status_code == 201, response.text
    return response.json()["key"]


def event(content="The region of staging is eu-west-1.", **fields):
    return {"session_id": "s1", "event_type": "observation", "content": content, **fields}


async def run_worker(app) -> None:
    worker = Worker(app.state.rem.sessions, app.state.rem.settings)
    while await worker.run_once():
        pass


async def test_authentication(app, api):
    for key in (None, "wrong"):
        async with client_for(app, key, "x") as anonymous:
            response = await anonymous.get("/memories")
            assert response.status_code == 401 and response.json()["error"]["code"] == "unauthenticated"
    key = await issue(api, role="viewer")
    async with client_for(app, key, api.params["agent_id"]) as viewer:
        await api.post("/agents", json={"agent_id": api.params["agent_id"]})
        assert (await viewer.get("/memories")).status_code == 200
        assert (await viewer.post("/experiences", json=event())).status_code == 403
        assert (await viewer.patch("/config", json={})).status_code == 403


async def test_revoked_key_stops_working(app, api):
    created = (await api.post("/api-keys", json={"name": "temp"})).json()
    async with client_for(app, created["key"]) as client:
        assert (await client.get("/agents")).status_code == 200
        assert (await api.delete(f"/api-keys/{created['id']}")).status_code == 204
        assert (await client.get("/agents")).status_code == 401


async def test_keys_are_stored_hashed_and_shown_once(app, api):
    key = await issue(api)
    listing = (await api.get("/api-keys")).text
    assert key not in listing
    async with app.state.rem.sessions() as db:
        assert key not in {k.key_hash for k in await db.scalars(select(ApiKey))}


async def test_agent_bound_key_cannot_reach_other_agents(app, api):
    memory = (await api.post("/memories", json={"content": "Secret plan for project falcon"})).json()
    key = await issue(api, agent_id="bound-agent")
    async with client_for(app, key) as bound:
        assert (await bound.post("/experiences", json=event())).status_code == 201  # agent_id is implied
        other = {"agent_id": api.params["agent_id"]}
        assert (await bound.get("/memories", params=other)).status_code == 403
        assert (await bound.get(f"/memories/{memory['id']}")).status_code == 404
        assert [a["agent_id"] for a in (await bound.get("/agents")).json()["items"]] == ["bound-agent"]
        assert (await bound.get("/evaluations")).status_code == 403


async def test_tenants_are_isolated(app, api):
    memory = (await api.post("/memories", json={"content": "Secret plan for project falcon"})).json()
    cycle = (await api.post("/sleep")).json()
    async with app.state.rem.sessions.begin() as db:
        tenant = Tenant(name=f"other-{uuid.uuid4()}")
        db.add(tenant)
        await db.flush()
        _, key = await create_api_key(db, tenant.id, "k", Role.ADMIN)
    async with client_for(app, key, api.params["agent_id"]) as stranger:
        assert (await stranger.get("/memories")).status_code == 404
        await stranger.post("/agents", json={"agent_id": api.params["agent_id"]})  # same name, other tenant
        assert (await stranger.get("/memories")).json()["items"] == []
        for method, path in (
            ("GET", f"/memories/{memory['id']}"),
            ("GET", f"/memories/{memory['id']}/history"),
            ("GET", f"/graph/{memory['id']}"),
            ("GET", f"/sleep/{cycle['id']}"),
            ("POST", f"/sleep/{cycle['id']}/cancel"),
        ):
            assert (await stranger.request(method, path)).status_code == 404, path
        response = await stranger.post("/memory/recall", json={"query": "project falcon"})
        assert response.json()["items"] == []


async def test_errors_are_structured_and_do_not_echo_input(api):
    response = await api.post("/experiences", json=event("top secret text", importance=7))
    error = response.json()["error"]
    assert response.status_code == 422 and error["code"] == "validation_failed"
    assert error["details"]["problems"][0]["field"] == "body.importance"
    assert "top secret" not in response.text and error["request_id"] == response.headers["x-request-id"]
    await api.post("/agents", json={"agent_id": api.params["agent_id"]})
    assert (await api.get("/memories", params={"cursor": "nonsense"})).status_code == 422
    assert (await api.post("/experiences", json=event("x" * 120_000))).status_code == 413


async def test_batch_is_atomic_and_deduplicated(api):
    items = [event("Build one passed"), event("Build two passed"), event("Build one passed")]
    body = (await api.post("/experiences/batch", json={"experiences": items})).json()
    assert (body["stored"], body["duplicates"]) == (2, 1)
    assert (await api.post("/experiences", json=items[0])).status_code == 200
    bad = {"experiences": [event("Build three passed"), event("")]}
    assert (await api.post("/experiences/batch", json=bad)).status_code == 422
    assert len((await api.get("/experiences")).json()["items"]) == 2


async def test_pagination_visits_every_row_once(api):
    await api.post("/experiences/batch", json={"experiences": [event(f"Event number {i}") for i in range(7)]})
    seen, cursor = [], None
    while True:
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        page = (await api.get("/experiences", params=params)).json()
        seen += [x["id"] for x in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 7


async def test_memory_edit_history_archive_restore(app, api):
    memory = (await api.post("/memories", json={"content": "Uploads are limited", "protected": True})).json()
    path = f"/memories/{memory['id']}"
    key = await issue(api, role="agent")
    async with client_for(app, key, api.params["agent_id"]) as agent:
        denied = await agent.patch(path, json={"content": "Uploads are unlimited", "reason": "no"})
        assert denied.status_code == 403  # protected memories need an admin
        assert (await agent.post(f"{path}/archive", json={"reason": "no"})).status_code == 403
    stale = await api.patch(path, json={"content": "x y", "reason": "r", "expected_version": 9})
    assert stale.status_code == 409
    assert (await api.patch(path, json={"reason": "r"})).status_code == 422
    edited = await api.patch(path, json={"content": "Uploads are limited to 10 MB", "reason": "detail"})
    assert edited.json()["version"] == 2
    assert (await api.post(f"{path}/archive", json={"reason": "old"})).json()["state"] == "archived"
    assert (await api.post(f"{path}/restore", json={"reason": "needed"})).json()["state"] == "provisional"
    assert (await api.post(f"{path}/restore", json={"reason": "again"})).status_code == 409
    history = (await api.get(f"{path}/history")).json()
    assert [v["change_type"] for v in history] == ["created", "edited", "archived", "restored"]
    actions = {a["action"] for a in (await api.get("/audit-logs")).json()["items"]}
    assert {"memory.edited", "memory.archived", "memory.restored"} <= actions


async def test_configuration(api):
    await api.post("/agents", json={"agent_id": api.params["agent_id"]})
    changed = await api.patch("/config", json={"sleep": {"idle_minutes": 5}})
    assert changed.json()["config"]["sleep"]["idle_minutes"] == 5 and changed.json()["version"] == 1
    assert changed.json()["config"]["sleep"]["experience_threshold"] == 100  # untouched
    for bad in ({"sleep": {"idle_minutes": 0}}, {"sleep": {"typo": 1}}, {"nope": {}}):
        assert (await api.patch("/config", json=bad)).status_code == 422


async def test_sleep_flow_and_read_models(app, api):
    await api.patch("/config", json={"sleep": {"on_session_end": True}})
    await api.post("/agents", json={"agent_id": api.params["agent_id"]})
    await api.patch("/config", json={"sleep": {"on_session_end": True}})
    await api.post("/sessions", json={"session_id": "s1"})
    await api.post("/experiences", json=event())
    ended = (await api.post("/sessions/s1/end", json={"outcome": "success"})).json()
    cycle_id = ended["sleep_cycle_id"]
    again = await api.post("/sleep")
    assert again.status_code == 200 and again.json()["id"] == cycle_id
    assert (await api.get("/overview")).json()["active_cycles"] == 1
    await run_worker(app)

    cycle = (await api.get(f"/sleep/{cycle_id}")).json()
    assert cycle["status"] == "completed" and cycle["trigger"] == "lifecycle"
    assert len(cycle["stages"]) == 10 and len(cycle["experience_ids"]) == 1
    assert cycle["changes"][0]["change_type"] == "created"

    recalled = (await api.post("/memory/recall", json={"query": "staging region"})).json()
    top = recalled["items"][0]
    assert top["memory"]["memory_type"] == "semantic" and len(top["evidence"]) == 1
    detail = (await api.get(f"/memories/{top['memory']['id']}")).json()
    assert detail["evidence"][0]["experience"]["content"].startswith("The region")
    assert detail["related"][0]["type"] == "derived_from"

    overview = (await api.get("/overview")).json()
    assert overview["consolidated_memories"] == 1 and overview["pending_experiences"] == 0
    assert overview["growth"][-1]["semantic"] == 1
    graph = (await api.get("/graph")).json()
    assert {n["kind"] for n in graph["nodes"]} >= {"semantic", "episodic"} and graph["edges"]
    near = (await api.get(f"/graph/{top['memory']['id']}")).json()
    assert len(near["nodes"]) >= 2
    assert (await api.get("/timeline")).json()["items"][0]["reason"]


async def test_recall_options_are_validated(api):
    await api.post("/memories", json={"content": "Kafka needs a longer timeout"})
    ok = await api.post("/memory/recall", json={"query": "kafka", "retrieval": {"strategy": "bm25"}})
    assert ok.json()["strategy"] == "bm25" and len(ok.json()["items"]) == 1
    bad = await api.post("/memory/recall", json={"query": "kafka", "retrieval": {"strategy": "magic"}})
    assert bad.status_code == 422


async def test_secrets_never_reach_storage(api):
    secret = "sk-" + "a1b2c3d4" * 5
    body = await api.post("/experiences", json=event(f"Used key {secret}", metadata={"password": "hunter2"}))
    assert secret not in body.text and "hunter2" not in body.text
    memory = await api.post("/memories", json={"content": f"The key is {secret}"})
    assert secret not in memory.text


async def test_rate_limit(app, database):
    settings = Settings(
        _env_file=None, database_url=database, bootstrap_api_key=ADMIN_KEY, rate_limit_per_minute=3
    )
    limited = create_app(settings)
    async with limited.router.lifespan_context(limited), client_for(limited, ADMIN_KEY) as client:
        codes = [(await client.get("/agents")).status_code for _ in range(9)]
        assert codes[0] == 200 and codes[-1] == 429
        response = await client.get("/agents")
        assert int(response.headers["retry-after"]) <= 60


async def test_health_and_metrics(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://rem.test"
    ) as client:
        assert (await client.get("/health/ready")).json() == {"status": "ready"}
        assert "rem_http_request_seconds" in (await client.get("/metrics")).text


async def test_evaluation_runs_on_the_worker(app, api):
    api.params = {}
    assert (await api.post("/evaluations/run", json={"configurations": ["nope"]})).status_code == 422
    body = {"name": "smoke", "seeds": [0], "sessions": 8, "configurations": ["no_memory", "raw"]}
    queued = await api.post("/evaluations/run", json=body)
    assert queued.status_code == 202
    await Worker(app.state.rem.sessions, app.state.rem.settings).run_once(JobType.EVALUATION)
    detail = (await api.get(f"/evaluations/{queued.json()['id']}")).json()
    assert detail["status"] == "completed", detail["error"]
    assert set(detail["summary"]["configurations"]) == {"no_memory", "raw"}
    export = await api.get(f"/evaluations/{detail['id']}/export", params={"format": "csv"})
    assert export.text.splitlines()[0].startswith("configuration,seed,task_success")
    async with app.state.rem.sessions() as db:
        assert not list(await db.scalars(select(Tenant.id).where(Tenant.name.startswith("bench-"))))
