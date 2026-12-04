from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from app.auth import is_authorized, unauthorized
from app.lib.importers import (
    import_daily_output,
    import_planning_capacity_master,
    import_plant_capacity,
    import_sales_commitments,
)

router = APIRouter()


async def _handle_upload(request: Request, importer: Callable[[bytes, str], Awaitable[dict]]):
    if not is_authorized(request):
        return unauthorized()

    form = await request.form()
    file = form.get("file")
    data = await file.read() if isinstance(file, UploadFile) else b""
    if not data:
        return JSONResponse({"success": False, "message": "No file selected."}, status_code=400)

    result = await importer(data, file.filename or "")
    return JSONResponse(result, status_code=200 if result["success"] else 422)


@router.post("/api/import/sales-commitments")
async def sales_commitments(request: Request):
    return await _handle_upload(request, import_sales_commitments)


@router.post("/api/import/plant-capacity")
async def plant_capacity(request: Request):
    return await _handle_upload(request, import_plant_capacity)


@router.post("/api/import/daily-output")
async def daily_output(request: Request):
    return await _handle_upload(request, import_daily_output)


@router.post("/api/import/planning-capacity-master")
async def planning_capacity_master(request: Request):
    return await _handle_upload(request, import_planning_capacity_master)
