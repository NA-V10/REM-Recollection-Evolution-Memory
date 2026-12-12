# API, worker, migrations and benchmark share this image.
FROM python:3.13-slim-bookworm AS build
WORKDIR /src
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
COPY packages/engine packages/engine
COPY apps/api apps/api
RUN pip install --no-cache-dir ./packages/engine[otel] ./apps/api

FROM python:3.13-slim-bookworm
RUN useradd --system --uid 10001 rem
COPY --from=build /venv /venv
WORKDIR /app
COPY alembic.ini .
COPY migrations migrations
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER rem
CMD ["rem-api"]
