import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth import is_authorized, unauthorized
from app.db import fetch_all, fetch_one, num, to_json
from app.lib.kpis import BEHIND_SQL, SHORT_SQL
from app.lib.plants import find_plant_by_code
from app.routes.params import int_param, text_param

router = APIRouter()


BATCH_COLUMNS = """b.id, b.batch_number as "batchNumber", b.plant_id as "plantId", b.stream,
  b.planned_qty as "plannedQty", b.actual_qty as "actualQty", b.planned_completion as "plannedCompletion",
  b.actual_completion as "actualCompletion", b.status, b.created_at as "createdAt", p.id as _plant_id,
  p.code as _plant_code, p.name as _plant_name, p.created_at as _plant_created_at"""

COMMITMENT_COLUMNS = """c.id, c.sales_order_number as "salesOrderNumber", c.sales_order_date as "salesOrderDate",
  c.required_date as "requiredDate", c.salesperson_name as "salespersonName", c.customer_name as "customerName",
  c.dispatch_location as "dispatchLocation", c.item_code as "itemCode", c.item_description as "itemDescription",
  c.balance_qty as "balanceQty", c.pallets_required as "palletsRequired", c.balance_value as "balanceValue",
  c.sub_pu as "subPu", c.product_subgroup as "productSubgroup", c.business_group as "businessGroup",
  c.mfg_plant_id as "mfgPlantId", c.import_id as "importId", c.created_at as "createdAt", p.id as _plant_id,
  p.code as _plant_code, p.name as _plant_name, p.created_at as _plant_created_at"""


def _nest_plant(row: dict) -> dict:
    """Moves the joined _plant_* columns into a nested `plant` object (null when unlinked)."""
    plant_id = row.pop("_plant_id")
    plant = {
        "id": plant_id,
        "code": row.pop("_plant_code"),
        "name": row.pop("_plant_name"),
        "createdAt": row.pop("_plant_created_at"),
    }
    row["plant"] = plant if plant_id is not None else None
    return row


def _where(conditions: list[str]) -> str:
    return f"where {' and '.join(conditions)}" if conditions else ""


@router.get("/api/batches")
async def batches(request: Request):
    if not is_authorized(request):
        return unauthorized()

    plant_code = text_param(request, "plant")
    stream = text_param(request, "stream")
    status = text_param(request, "status")
    schedule = request.query_params.get("schedule")
    search = (request.query_params.get("search") or "").strip()
    page = int_param(request, "page", 1, low=1)
    # Capped at 500 (not 100) so the Batch Schedule Timeline, which pulls the full set in one call, sees every batch.
    page_size = int_param(request, "pageSize", 25, low=1, high=500)

    # "Scope" = every filter except schedule — this is what the on-track/behind
    # summary tiles reflect, so they stay meaningful even when the table itself
    # is narrowed to just one schedule state.
    params: dict = {}
    scope: list[str] = []
    if plant_code:
        plant = await find_plant_by_code(plant_code)
        if plant:
            scope.append("plant_id = %(plant_id)s")
            params["plant_id"] = plant["id"]
        else:
            scope.append("false")
    if stream:
        scope.append("stream = %(stream)s")
        params["stream"] = stream
    if status:
        scope.append("status = %(status)s")
        params["status"] = status
    if search:
        scope.append("batch_number ilike %(search)s")
        params["search"] = f"%{search}%"

    has_schedule_filter = schedule in ("behind", "on_track")
    table = list(scope)
    if schedule == "behind":
        table.append(BEHIND_SQL)
    elif schedule == "on_track":
        table.append(f"not ({BEHIND_SQL})")

    total_row, scope_row, rows = await asyncio.gather(
        fetch_one(f"select count(*) as total from batches {_where(table)}", params),
        fetch_one(
            f"select count(*) filter (where {BEHIND_SQL}) as behind, count(*) as scope_total "
            f"from batches {_where(scope)}",
            params,
        ),
        fetch_all(
            f"select {BATCH_COLUMNS} from (select * from batches {_where(table)}) b "
            "left join plants p on p.id = b.plant_id "
            "order by b.planned_completion desc limit %(limit)s offset %(offset)s",
            {**params, "limit": page_size, "offset": (page - 1) * page_size},
        ),
    )

    total = int(total_row["total"])
    behind = int(scope_row["behind"])
    scope_total = int(scope_row["scope_total"]) if has_schedule_filter else total

    return JSONResponse(
        to_json(
            {
                "batches": [_nest_plant(r) for r in rows],
                "total": total,
                "page": page,
                "pageSize": page_size,
                "summary": {"total": scope_total, "behind": behind, "onTrack": scope_total - behind},
            }
        )
    )


@router.get("/api/commitments")
async def commitments(request: Request):
    if not is_authorized(request):
        return unauthorized()

    plant_code = text_param(request, "plant")
    business_group = text_param(request, "businessGroup")
    status = request.query_params.get("status")
    search = (request.query_params.get("search") or "").strip()
    page = int_param(request, "page", 1, low=1)
    page_size = int_param(request, "pageSize", 25, low=1, high=100)

    # "Scope" = every filter except status — the short/on-track/value summary
    # tiles reflect this, so they stay meaningful even when the table itself
    # is narrowed to just one status.
    params: dict = {}
    scope: list[str] = []
    if plant_code:
        plant = await find_plant_by_code(plant_code)
        if plant:
            scope.append("mfg_plant_id = %(plant_id)s")
            params["plant_id"] = plant["id"]
        else:
            scope.append("false")
    if business_group:
        scope.append("business_group = %(business_group)s")
        params["business_group"] = business_group
    if search:
        scope.append("(sales_order_number ilike %(search)s or customer_name ilike %(search)s)")
        params["search"] = f"%{search}%"

    has_status_filter = status in ("short", "on_track")
    table = list(scope)
    if status == "short":
        table.append(SHORT_SQL)
    elif status == "on_track":
        table.append(f"not ({SHORT_SQL})")

    total_row, scope_row, rows, business_group_rows = await asyncio.gather(
        fetch_one(f"select count(*) as total from sales_commitments {_where(table)}", params),
        fetch_one(
            f"select count(*) filter (where {SHORT_SQL}) as short, count(*) as scope_total, "
            f"coalesce(sum(balance_value), 0) as total_balance_value from sales_commitments {_where(scope)}",
            params,
        ),
        fetch_all(
            f"select {COMMITMENT_COLUMNS} from (select * from sales_commitments {_where(table)}) c "
            "left join plants p on p.id = c.mfg_plant_id "
            "order by c.sales_order_date desc limit %(limit)s offset %(offset)s",
            {**params, "limit": page_size, "offset": (page - 1) * page_size},
        ),
        fetch_all(
            "select distinct business_group from sales_commitments "
            "where business_group is not null order by business_group"
        ),
    )

    total = int(total_row["total"])
    short = int(scope_row["short"])
    scope_total = int(scope_row["scope_total"]) if has_status_filter else total

    return JSONResponse(
        to_json(
            {
                "commitments": [_nest_plant(r) for r in rows],
                "total": total,
                "page": page,
                "pageSize": page_size,
                "businessGroups": [r["business_group"] for r in business_group_rows],
                "summary": {
                    "total": scope_total,
                    "short": short,
                    "onTrack": scope_total - short,
                    "totalBalanceValue": num(scope_row["total_balance_value"]),
                },
            }
        )
    )
