# Resin Ops backend — agent notes

- Python FastAPI app (`app/main.py`). Run with `uv run uvicorn app.main:app --port 3002 --reload`.
- The frontend depends on the exact JSON shapes: numeric columns are returned as strings (e.g. `"246.00"`), dates as `yyyy-mm-dd`, and list rows use camelCase keys with a nested `plant`. Use `app.db.to_json` / `num` rather than FastAPI's default encoder, which would turn Decimals into floats.
- Raw SQL via psycopg (no ORM). The schema is in `db/schema.sql`; don't change it without updating the live Neon database.
