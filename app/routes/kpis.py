import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth import is_authorized, unauthorized
from app.db import to_json
from app.lib.capacity import get_capacity_by_stream as get_capacity_by_plant_and_stream
from app.lib.kpis import (
    current_month_range,
    get_batch_due_date_counts,
    get_batches_behind_count,
    get_batches_schedule_summary,
    get_capacity_by_stream,
    get_capacity_utilization,
    get_commitments_aging,
    get_commitments_short_count,
    get_daily_trend,
    get_monthly_output_summary,
    get_output_by_plant,
)

router = APIRouter()


@router.get("/api/kpis")
async def kpis(request: Request):
    if not is_authorized(request):
        return unauthorized()

    (
        output,
        capacity,
        batches_behind,
        commitments_short,
        daily_trend,
        capacity_by_stream,
        output_by_plant,
        batches_schedule,
        commitments_aging,
        batch_due_dates,
        capacity_by_plant_and_stream,
    ) = await asyncio.gather(
        get_monthly_output_summary(),
        get_capacity_utilization(),
        get_batches_behind_count(),
        get_commitments_short_count(),
        get_daily_trend(),
        get_capacity_by_stream(),
        get_output_by_plant(),
        get_batches_schedule_summary(),
        get_commitments_aging(),
        get_batch_due_date_counts(),
        get_capacity_by_plant_and_stream(current_month_range()[0]),
    )

    return JSONResponse(
        to_json(
            {
                "output": output,
                "capacity": capacity,
                "batchesBehind": batches_behind,
                "commitmentsShort": commitments_short,
                "dailyTrend": daily_trend,
                "capacityByStream": capacity_by_stream,
                "outputByPlant": output_by_plant,
                "batchesSchedule": batches_schedule,
                "commitmentsAging": commitments_aging,
                "batchDueDates": batch_due_dates,
                "capacityByPlantAndStream": capacity_by_plant_and_stream,
            }
        )
    )
