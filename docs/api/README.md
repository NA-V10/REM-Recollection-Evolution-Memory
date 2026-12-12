# REST API

The full reference, generated from the code, is at `/docs` on a running API. Everything below is under `/api/v1`.

## Basics

- **Authentication:** `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- **Agent:** every endpoint about memory takes `?agent_id=`. A key bound to one agent does not need it. Recording
  creates an unknown agent; reading one returns 404.
- **Roles:** `viewer` reads, `agent` also records and sleeps, `admin` also manages configuration, approvals, keys and
  benchmarks.
- **Paging:** lists return `{"items": [...], "next_cursor": "..."}`. Pass `cursor` to get the next page.
- **Errors:** `{"error": {"code", "message", "details", "request_id"}}`. A 429 carries `Retry-After`.

```bash
curl -X POST "localhost:8000/api/v1/memory/recall?agent_id=coding-agent" \
  -H "Authorization: Bearer $REM_API_KEY" -H "Content-Type: application/json" \
  -d '{"query": "staging region", "limit": 5}'
```

## Endpoints

| Area | Endpoints |
|---|---|
| Agents | `POST, GET /agents` · `DELETE /agents/{agent_id}` (erases all its data) |
| Sessions | `POST, GET /sessions` · `POST /sessions/{session_id}/end` |
| Experiences | `POST, GET /experiences` · `POST /experiences/batch` |
| Memories | `POST, GET /memories` · `GET, PATCH /memories/{id}` · `GET /memories/{id}/history` · `POST /memories/{id}/archive`, `/restore`, `/links` |
| Recall | `POST /memory/recall` |
| Sleep | `POST, GET /sleep` · `GET /sleep/{id}` · `POST /sleep/{id}/cancel` |
| Governance | `GET /proposals` · `POST /proposals/{id}/approve`, `/reject` · `GET /audit-logs` |
| Insight | `GET /overview` · `GET /timeline` · `GET /graph` · `GET /graph/{node_id}?depth=` |
| Configuration | `GET, PATCH /config` · `POST, GET /api-keys` · `DELETE /api-keys/{id}` |
| Evaluation | `POST /evaluations/run` · `GET /evaluations` · `GET /evaluations/configurations` · `GET /evaluations/{id}` · `GET /evaluations/{id}/export?format=json\|csv` |

Outside `/api/v1`: `/health/live`, `/health/ready` and `/metrics`.
