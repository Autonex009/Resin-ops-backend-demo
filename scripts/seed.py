"""Seeds the initial plant. Run with: uv run python -m scripts.seed"""

import asyncio

from app import main  # noqa: F401  (loads .env.local)
from app.db import execute


async def seed():
    await execute("insert into plants (code, name) values ('DMP1', 'Dahej') on conflict do nothing")
    print("Seeded plants.")


if __name__ == "__main__":
    asyncio.run(seed())
