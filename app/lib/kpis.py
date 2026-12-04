import asyncio
from datetime import date, datetime, timezone

from app.db import fetch_all, fetch_one, js_round, num
from app.lib.plan_vs_actual import days_in_month, next_month_date

BEHIND_SQL = """((actual_completion is not null and actual_completion > planned_completion)
  or (actual_completion is null and planned_completion < current_date))"""

SHORT_SQL = "required_date < current_date and balance_qty > 0"


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def current_month_range() -> tuple[str, str]:
    start = today_utc().replace(day=1).isoformat()
    return start, next_month_date(start)


def month_range(month: str | None) -> tuple[str, str]:
    return (month, next_month_date(month)) if month else current_month_range()


async def _sum_output(start: str, end: str) -> float:
    row = await fetch_one(
        "select coalesce(sum(actual_qty), 0) as actual from daily_outputs where output_date >= %s and output_date < %s",
        (start, end),
    )
    return num(row["actual"])


async def _sum_planned(start: str) -> float:
    row = await fetch_one(
        "select coalesce(sum(planned_qty), 0) as planned from production_plans where plan_month = %s", (start,)
    )
    return num(row["planned"])


async def get_monthly_output_summary(month: str | None = None):
    start, end = month_range(month)
    actual, planned = await asyncio.gather(_sum_output(start, end), _sum_planned(start))
    return {"actual": actual, "planned": planned, "month": start}


async def get_capacity_utilization(month: str | None = None):
    start, end = month_range(month)
    actual, capacity_row = await asyncio.gather(
        _sum_output(start, end),
        fetch_one(
            "select coalesce(sum(monthly_capacity_qty), 0) as capacity from plant_capacities where effective_month = %s",
            (start,),
        ),
    )
    return {"actual": actual, "capacity": num(capacity_row["capacity"]), "month": start}


async def get_batches_behind_count() -> int:
    row = await fetch_one(f"select count(*) as count from batches where {BEHIND_SQL}")
    return int(row["count"])


# Cumulative actual output vs a straight-line pace toward the monthly plan,
# aggregated across all plants/streams — the trend behind the Overview KPIs.
async def get_daily_trend(month: str | None = None):
    start, end = month_range(month)
    total_planned, rows = await asyncio.gather(
        _sum_planned(start),
        fetch_all(
            "select output_date as day, sum(actual_qty) as actual from daily_outputs "
            "where output_date >= %s and output_date < %s group by output_date",
            (start, end),
        ),
    )

    actual_by_day = {r["day"].isoformat(): float(r["actual"]) for r in rows}
    n_days = days_in_month(start)

    running = 0.0
    points = []
    for day in range(1, n_days + 1):
        date_str = f"{start[0:7]}-{day:02d}"
        running += actual_by_day.get(date_str, 0)
        target = js_round((total_planned / n_days) * day) if total_planned > 0 else 0
        points.append({"day": date_str, "actual": num(running), "target": target})
    return points


# Capacity utilization per stream, summed across all plants — the breakdown
# behind the single aggregate Capacity Utilization KPI.
async def get_capacity_by_stream(month: str | None = None):
    start, end = month_range(month)
    capacity_rows, actual_rows = await asyncio.gather(
        fetch_all(
            "select stream, sum(monthly_capacity_qty) as capacity from plant_capacities "
            "where effective_month = %s group by stream",
            (start,),
        ),
        fetch_all(
            "select stream, sum(actual_qty) as actual from daily_outputs "
            "where output_date >= %s and output_date < %s group by stream",
            (start, end),
        ),
    )
    capacity_by_stream = {r["stream"]: num(r["capacity"]) for r in capacity_rows}
    actual_by_stream = {r["stream"]: num(r["actual"]) for r in actual_rows}

    result = []
    for stream in ("cation", "anion", "mixed_bed"):
        capacity = capacity_by_stream.get(stream, 0)
        actual = actual_by_stream.get(stream, 0)
        result.append(
            {
                "stream": stream,
                "capacity": capacity,
                "actual": actual,
                "utilizationPct": js_round((actual / capacity) * 100) if capacity > 0 else 0,
            }
        )
    return result


async def get_commitments_short_count() -> int:
    row = await fetch_one(f"select count(*) as count from sales_commitments where {SHORT_SQL}")
    return int(row["count"])


# Actual vs planned output per plant this month — the plant-level breakdown
# behind the aggregate Plan Attainment KPI.
async def get_output_by_plant(month: str | None = None):
    start, end = month_range(month)
    actual_rows, planned_rows, all_plants = await asyncio.gather(
        fetch_all(
            "select plant_id, sum(actual_qty) as actual from daily_outputs "
            "where output_date >= %s and output_date < %s group by plant_id",
            (start, end),
        ),
        fetch_all(
            "select plant_id, sum(planned_qty) as planned from production_plans where plan_month = %s group by plant_id",
            (start,),
        ),
        fetch_all("select id, code, name from plants order by code"),
    )
    actual_by_plant = {r["plant_id"]: num(r["actual"]) for r in actual_rows}
    planned_by_plant = {r["plant_id"]: num(r["planned"]) for r in planned_rows}

    points = [
        {
            "plantCode": p["code"],
            "plantName": p["name"],
            "actual": actual_by_plant.get(p["id"], 0),
            "planned": planned_by_plant.get(p["id"], 0),
        }
        for p in all_plants
    ]
    return [p for p in points if p["actual"] > 0 or p["planned"] > 0]


# The count breakdown behind the single Batches Behind KPI.
async def get_batches_schedule_summary():
    total_row, behind = await asyncio.gather(
        fetch_one("select count(*) as total from batches"), get_batches_behind_count()
    )
    return {"onTrack": int(total_row["total"]) - behind, "behind": behind}


AGING_BUCKETS = ["Overdue", "0-7 days", "8-14 days", "15-21 days", "22+ days"]


# Open commitments (balance > 0) bucketed by days until required — a
# forward-looking risk pipeline, not just the already-late count.
async def get_commitments_aging():
    rows = await fetch_all(
        "select required_date from sales_commitments where required_date is not null and balance_qty > 0"
    )
    counts = {b: 0 for b in AGING_BUCKETS}
    today = today_utc()

    for row in rows:
        days_until = (row["required_date"] - today).days
        if days_until < 0:
            bucket = "Overdue"
        elif days_until <= 7:
            bucket = "0-7 days"
        elif days_until <= 14:
            bucket = "8-14 days"
        elif days_until <= 21:
            bucket = "15-21 days"
        else:
            bucket = "22+ days"
        counts[bucket] += 1

    return [{"bucket": b, "count": counts[b]} for b in AGING_BUCKETS]


# Batches due (any status) per day this month — surfaces workload clustering
# that a flat behind/on-track count can't show.
async def get_batch_due_date_counts(month: str | None = None):
    start, end = month_range(month)
    rows = await fetch_all(
        "select planned_completion as day, count(*) as count from batches "
        "where planned_completion >= %s and planned_completion < %s group by planned_completion",
        (start, end),
    )
    count_by_day = {r["day"].isoformat(): int(r["count"]) for r in rows}

    points = []
    for day in range(1, days_in_month(start) + 1):
        date_str = f"{start[0:7]}-{day:02d}"
        points.append({"day": date_str, "count": count_by_day.get(date_str, 0)})
    return points
