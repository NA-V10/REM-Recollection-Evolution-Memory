# Deployment and security

`docker-compose.yml` is for one machine. It publishes every port on `127.0.0.1` only.

## Before others can reach it

1. **Put the dashboard behind your own sign-in.** It has no user accounts. Whoever opens it acts with its API key. It
   refuses host names that are not listed in `REM_DASHBOARD_HOSTS`.
2. **Use TLS.** REM serves plain HTTP. Terminate TLS in a reverse proxy.
3. **Block `/metrics` and `/health` from outside.** They need no key. They contain counts and timings, not content.
4. **Give each agent its own key,** bound to that agent with the `agent` role, through `POST /api-keys`. The key from
   `.env` is an admin key.
5. **Back up PostgreSQL.** It holds everything. Redis holds only rate-limit counters.

**Changing the admin key:** a new `REM_API_KEY` adds a key; the old one keeps working until you revoke it with
`DELETE /api-keys/{id}`.

## Data that leaves your machine

With an LLM or embedding provider configured, experience text is sent to it. Without one, nothing leaves.
Detected secrets are redacted before storage, so also before sending, but detection works by patterns and can miss.

## Running it

- **Scaling:** run as many `rem-worker` and `rem-api` processes as you need. Jobs are leased, so two workers never
  commit the same cycle. Set `REM_REDIS_URL` so that API processes share rate limits.
- **Migrations:** run `alembic upgrade head` before starting a new version. Compose does.
- **Stopping a worker** releases its job. Killing it delays the job until the lease ends (60 seconds by default).
- **Logs** are JSON lines. API keys and request bodies are not logged.
- **Metrics** are at `/metrics` on the API, and on the worker if you set `REM_WORKER_METRICS_PORT`.
- **Traces** go to `REM_OTLP_ENDPOINT` by OTLP over HTTP, which Langfuse and most tracing tools accept. Put
  credentials in `OTEL_EXPORTER_OTLP_HEADERS`. This export has not been tested against a real collector.

All settings are environment variables that start with `REM_`; see
[`config.py`](../../packages/engine/src/rem_engine/core/config.py). Policies such as sleep triggers are stored per
agent instead, and changed on the configuration page or with `PATCH /config`.

## Erasing data

Sleep only archives. To erase an agent and everything it recorded, call `DELETE /api/v1/agents/{agent_id}`. It cannot
be undone. Backups and your model provider may keep copies.
