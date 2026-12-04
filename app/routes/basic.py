from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth import is_authorized, unauthorized
from app.db import to_json
from app.lib.capacity import get_capacity_by_stream
from app.lib.plan_vs_actual import get_daily_plan_vs_actual
from app.lib.plants import find_plant_by_code, list_plants
from app.routes.params import text_param

router = APIRouter()


@router.get("/")
async def health():
    return JSONResponse({"service": "resin-ops-api", "status": "ok"})


@router.get("/api/plants")
async def plants(request: Request):
    if not is_authorized(request):
        return unauthorized()
    return JSONResponse(to_json({"plants": await list_plants()}))


@router.get("/api/capacity")
async def capacity(request: Request):
    if not is_authorized(request):
        return unauthorized()

    month = text_param(request, "month")
    if not month:
        return JSONResponse({"error": "month is required"}, status_code=400)

    return JSONResponse(to_json({"rows": await get_capacity_by_stream(month)}))


@router.get("/api/plan-vs-actual")
async def plan_vs_actual(request: Request):
    if not is_authorized(request):
        return unauthorized()

    plant_code = text_param(request, "plant")
    stream = text_param(request, "stream")
    month = text_param(request, "month")

    if not month:
        return JSONResponse({"error": "month is required"}, status_code=400)

    plant_id = None
    if plant_code:
        plant = await find_plant_by_code(plant_code)
        if not plant:
            return JSONResponse({"rows": []})
        plant_id = plant["id"]

    rows = await get_daily_plan_vs_actual(month=month, plant_id=plant_id, stream=stream)
    return JSONResponse({"rows": rows})
