from app.db import fetch_all

PLANT_COLUMNS = 'id, code, name, created_at as "createdAt"'


async def list_plants():
    return await fetch_all(f"select {PLANT_COLUMNS} from plants order by code")


async def find_plant_by_code(code: str):
    rows = await fetch_all(f"select {PLANT_COLUMNS} from plants where code = %s limit 1", (code,))
    return rows[0] if rows else None
