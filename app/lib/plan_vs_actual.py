import asyncio
import calendar

from app.db import fetch_all, fetch_one, js_round


def next_month_date(month: str) -> str:
    year, m = int(month[0:4]), int(month[5:7])
    return f"{year + 1}-01-01" if m == 12 else f"{year}-{m + 1:02d}-01"


def days_in_month(month: str) -> int:
    return calendar.monthrange(int(month[0:4]), int(month[5:7]))[1]


# "Planned" is the monthly production plan spread evenly across the days of
# the month — the same basis the Overview page's daily trend chart uses (see
# get_daily_trend in kpis.py). plant_id/stream are optional: omitting either
# aggregates (sums) across every plant/stream, for an "all plants" view.
async def get_daily_plan_vs_actual(*, month: str, plant_id: str | None = None, stream: str | None = None):
    month_start = month[0:7] + "-01"
    month_end = next_month_date(month_start)

    plan_where = ["plan_month = %(start)s"]
    output_where = ["output_date >= %(start)s", "output_date < %(end)s"]
    if plant_id:
        plan_where.append("plant_id = %(plant_id)s")
        output_where.append("plant_id = %(plant_id)s")
    if stream:
        plan_where.append("stream = %(stream)s")
        output_where.append("stream = %(stream)s")
    params = {"start": month_start, "end": month_end, "plant_id": plant_id, "stream": stream}

    plan_row, output_rows = await asyncio.gather(
        fetch_one(
            f"select coalesce(sum(planned_qty), 0) as total from production_plans where {' and '.join(plan_where)}",
            params,
        ),
        fetch_all(
            f"select output_date as day, sum(actual_qty) as actual from daily_outputs "
            f"where {' and '.join(output_where)} group by output_date",
            params,
        ),
    )

    actual_by_day = {r["day"].isoformat(): str(r["actual"]) for r in output_rows}
    num_days = days_in_month(month_start)
    daily_planned = str(js_round(float(plan_row["total"]) / num_days))

    rows = []
    for day in range(1, num_days + 1):
        date_str = f"{month_start[0:7]}-{day:02d}"
        rows.append({"day": date_str, "planned": daily_planned, "actual": actual_by_day.get(date_str, "0")})
    return rows
