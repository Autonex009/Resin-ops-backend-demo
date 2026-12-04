# Resin Ops — Backend

REST API for the Resin Ops production planning platform (Thermax ion exchange resin manufacturing, Phase 1). Python [FastAPI](https://fastapi.tiangolo.com/) app — no UI. Owns the Neon Postgres connection (psycopg).

Frontend dashboard lives in a separate repo: [Autonex009/Resin-ops](https://github.com/Autonex009/Resin-ops).

## Getting Started

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run uvicorn app.main:app --port 3002 --reload   # http://localhost:3002
```

Requires a `.env.local` with:

- `DATABASE_URL` — Neon Postgres connection string
- `INTERNAL_API_KEY` — shared secret; every request must send it as the `x-internal-api-key` header. Must match the value configured on the frontend.
- `DEEPSEEK_API_KEY` — optional; enables `POST /api/chat` (also `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`)
- `IMPORT_DATE_ORDER` — optional; `dmy` to read ambiguous slash dates day-first (default month-first)

## Database

Schema lives in `db/schema.sql` (unchanged from the Drizzle schema the Next.js backend used).

```bash
psql "$DATABASE_URL" -f db/schema.sql   # create the schema on a fresh database
uv run python -m scripts.seed           # seed initial plant data
```

## Endpoints

- `GET /api/kpis` — overview KPIs (plan attainment, capacity utilization, batches behind)
- `GET /api/plants` — list plants
- `GET /api/plan-vs-actual?plant=&stream=&month=` — day-by-day planned vs actual
- `GET /api/capacity?month=` — capacity utilization by plant/stream
- `GET /api/batches` — batch schedule
- `GET /api/commitments` — sales commitments
- `POST /api/chat` — data-aware assistant (DeepSeek)
- `POST /api/import/sales-commitments` — multipart file upload
- `POST /api/import/plant-capacity` — multipart file upload
- `POST /api/import/daily-output` — multipart file upload
- `POST /api/import/planning-capacity-master` — multipart file upload

All endpoints (except the root health check) require the `x-internal-api-key` header.

## Deploying

Deploys to Vercel as a FastAPI app (`vercel.json` sets the framework; the entrypoint is `app/main.py`).
