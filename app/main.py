from pathlib import Path

from dotenv import load_dotenv

# Local dev reads .env.local, like `next dev` did; on Vercel the project env vars are already set.
load_dotenv(Path(__file__).resolve().parent.parent / ".env.local")

from fastapi import FastAPI  # noqa: E402

from app.routes import basic, chat, imports, kpis, lists  # noqa: E402

app = FastAPI(title="Resin Ops API", docs_url=None, redoc_url=None, openapi_url=None)

for module in (basic, kpis, lists, imports, chat):
    app.include_router(module.router)
