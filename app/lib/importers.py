import re
from typing import Any

from psycopg import AsyncConnection

from app.db import get_pool
from app.lib.import_helpers import (
    PROVISIONAL_LEAD_TIME_DAYS,
    add_days,
    js_number_string,
    normalize_row,
    normalize_stream,
    parse_number,
    pick,
    to_date_string,
    to_month_date,
)
from app.lib.spreadsheet import parse_spreadsheet, parse_workbook_grids


def _text(value: Any) -> str:
    return "" if value is None else str(value)


async def _one(conn: AsyncConnection, query: str, params: Any = None):
    cur = await conn.execute(query, params)
    return await cur.fetchone()


async def _create_import(conn: AsyncConnection, file_type: str, file_name: str, row_count: int):
    row = await _one(
        conn,
        "insert into file_imports (file_type, file_name, row_count) values (%s, %s, %s) returning id",
        (file_type, file_name, row_count),
    )
    return row["id"]


async def _upsert_plant(conn: AsyncConnection, code: str, name: str | None = None):
    trimmed_code = code.strip()
    existing = await _one(conn, "select id from plants where code = %s limit 1", (trimmed_code,))
    if existing:
        return existing["id"]
    created = await _one(
        conn,
        "insert into plants (code, name) values (%s, %s) returning id",
        (trimmed_code, (name or "").strip() or trimmed_code),
    )
    return created["id"]


# For sheets that give us a plant NAME but no code (e.g. "Jhagadia Plant" —
# Thermax hasn't told us their plant-code convention for this plant). Reuse
# an existing plant by name if one exists; otherwise derive a placeholder
# code so a plant record can exist at all. This code is a guess and should
# be reconciled once Thermax confirms real codes for these plants.
async def _upsert_plant_by_name(conn: AsyncConnection, name: str):
    trimmed_name = name.strip()
    existing = await _one(conn, "select id from plants where name = %s limit 1", (trimmed_name,))
    if existing:
        return existing["id"]

    # Derive a placeholder code from the name, but never reuse a code that
    # already belongs to a *different* plant — two names sharing a 3-letter
    # prefix (e.g. "Jhagadia" and "Jhajjar" → both "JHA") would otherwise be
    # silently merged into one plant. Walk PREFIX1, PREFIX2, … until a code is
    # free (or already owned by this exact name).
    base = re.sub(r"[^a-zA-Z0-9]", "", trimmed_name)[0:3].upper() or "PLT"
    n = 1
    while True:
        code = f"{base}{n}"
        clash = await _one(conn, "select id, name from plants where code = %s limit 1", (code,))
        if not clash:
            return await _upsert_plant(conn, code, trimmed_name)
        if clash["name"] == trimmed_name:
            return clash["id"]
        n += 1


def _failure(error: Exception) -> dict:
    return {"success": False, "message": str(error)}


async def import_sales_commitments(data: bytes, file_name: str) -> dict:
    try:
        rows = parse_spreadsheet(data)
        if not rows:
            return {"success": False, "message": "File has no rows."}

        pool = await get_pool()
        async with pool.connection() as conn:
            import_id = await _create_import(conn, "sales_commitment", file_name, len(rows))

            for row in rows:
                r = normalize_row(row)
                plant_code = _text(pick(r, "Mfg. Plant")).strip()
                plant_id = await _upsert_plant(conn, plant_code) if plant_code else None

                sales_order_date = to_date_string(pick(r, "Sales Order Date"))
                required_date_raw = pick(r, "Required Date")
                required_date = (
                    to_date_string(required_date_raw)
                    if required_date_raw
                    else add_days(sales_order_date, PROVISIONAL_LEAD_TIME_DAYS)
                )

                await conn.execute(
                    """
                    insert into sales_commitments (
                      sales_order_number, sales_order_date, required_date, salesperson_name, customer_name,
                      dispatch_location, item_code, item_description, balance_qty, pallets_required,
                      balance_value, sub_pu, product_subgroup, business_group, mfg_plant_id, import_id
                    ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        _text(pick(r, "Sales Order Number")),
                        sales_order_date,
                        required_date,
                        _text(pick(r, "Salesperson Name")) or None,
                        _text(pick(r, "Customer Name")),
                        _text(
                            pick(r, "Container Dispatch Location (Plant-internal)", "Container Dispatch Location")
                        )
                        or None,
                        _text(pick(r, "Item Code", "Item")),
                        _text(pick(r, "Item Description")) or None,
                        parse_number(pick(r, "Sales Order Primary Balance Qty")),
                        parse_number(pick(r, "Pallets Required", "Pallets")),
                        parse_number(pick(r, "Sales Order Balance Value")),
                        _text(pick(r, "SUB PU")) or None,
                        _text(pick(r, "Product Subgroup")) or None,
                        _text(pick(r, "Business Group")) or None,
                        plant_id,
                        import_id,
                    ),
                )

        return {"success": True, "message": f"Imported {len(rows)} sales commitment rows."}
    except Exception as error:
        return _failure(error)


async def import_plant_capacity(data: bytes, file_name: str) -> dict:
    try:
        rows = parse_spreadsheet(data)
        if not rows:
            return {"success": False, "message": "File has no rows."}

        pool = await get_pool()
        async with pool.connection() as conn:
            import_id = await _create_import(conn, "plant_capacity", file_name, len(rows))

            for row in rows:
                plant_id = await _upsert_plant(conn, _text(row.get("Plant Code")), _text(row.get("Plant Name")))
                await conn.execute(
                    """
                    insert into plant_capacities (
                      plant_id, stream, sub_product, product, monthly_capacity_qty, effective_month, import_id
                    ) values (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        plant_id,
                        normalize_stream(row.get("Stream")),
                        _text(row.get("Sub Product")),
                        _text(row.get("Product")),
                        parse_number(row.get("Monthly Capacity Qty")),
                        to_month_date(row.get("Effective Month")),
                        import_id,
                    ),
                )

        return {"success": True, "message": f"Imported {len(rows)} plant capacity rows."}
    except Exception as error:
        return _failure(error)


_UPSERT_DAILY_OUTPUT = """
    insert into daily_outputs (plant_id, stream, output_date, actual_qty, import_id)
    values (%(plant_id)s, %(stream)s, %(output_date)s, %(actual_qty)s, %(import_id)s)
    on conflict (plant_id, stream, output_date)
    do update set actual_qty = excluded.actual_qty, import_id = excluded.import_id
"""


async def import_daily_output(data: bytes, file_name: str) -> dict:
    try:
        rows = parse_spreadsheet(data)
        if not rows:
            return {"success": False, "message": "File has no rows."}

        pool = await get_pool()
        async with pool.connection() as conn:
            import_id = await _create_import(conn, "daily_output", file_name, len(rows))

            for row in rows:
                plant_id = await _upsert_plant(conn, _text(row.get("Plant Code")))
                await conn.execute(
                    _UPSERT_DAILY_OUTPUT,
                    {
                        "plant_id": plant_id,
                        "stream": normalize_stream(row.get("Stream")),
                        "output_date": to_date_string(row.get("Date")),
                        "actual_qty": parse_number(row.get("Actual Qty")),
                        "import_id": import_id,
                    },
                )

        return {"success": True, "message": f"Imported {len(rows)} daily output rows."}
    except Exception as error:
        return _failure(error)


# Thermax's "Planning-Capacity Master" export: one sheet per plant, laid out
# as a wide pivot rather than one-row-per-record. Row 2 holds the plant name
# ("Jhagadia Plant"); row 4 is the header row, where column A reads
# "<Stream> (Product Type)" — the whole sheet is scoped to that one stream.
# Data rows start at row 5: columns A-G are Product/Monthly Req/Prod
# Plan/Output/C-T, and every column from H onward is a repeating (date, A
# shift, B shift, C shift) group — monthly placeholder dates first, then
# real daily dates.
#
# There's no column that represents a hard capacity ceiling (only planning
# figures), so this feeds Plan vs Actual, not Capacity Utilization:
# "Prod Plan" summed across products -> one monthly production plan row per
# plant/stream; the daily shift columns summed (A+B+C, across products) ->
# daily output rows. Sheets that don't match this shape (Commitment File,
# Tracker, Summary) are skipped.
async def import_planning_capacity_master(data: bytes, file_name: str) -> dict:
    def cell(grid: list[list[str]], r: int, c: int) -> str:
        return grid[r][c] if r < len(grid) and c < len(grid[r]) else ""

    try:
        sheets = parse_workbook_grids(data)

        pool = await get_pool()
        async with pool.connection() as conn:
            import_id = await _create_import(conn, "planning_capacity_master", file_name, len(sheets))

            plans_written = 0
            output_rows_written = 0
            sheets_processed = 0

            for sheet in sheets:
                grid = sheet.grid
                plant_name_raw = cell(grid, 1, 0).strip()
                type_header_raw = cell(grid, 3, 0).strip()
                if not plant_name_raw or not type_header_raw:
                    continue

                try:
                    stream = normalize_stream(type_header_raw)
                except ValueError:
                    continue

                plant_name = re.sub(r"\s+plant$", "", plant_name_raw, flags=re.IGNORECASE).strip() or plant_name_raw
                plant_id = await _upsert_plant_by_name(conn, plant_name)

                header_row = grid[3] if len(grid) > 3 else []
                date_row = grid[2] if len(grid) > 2 else []

                # Shift-triple columns start after the fixed A-G columns; each date
                # owns 3 columns (A/B/C shift). The sheet mixes two kinds of date
                # column: one placeholder date per month (always the 8th — a template
                # artifact, not real output) and a real day-by-day block for the
                # current reporting month. Group by month and keep only the month
                # that has more than one distinct day — that's the real daily data.
                all_date_cols: list[tuple[str, int]] = []
                for col in range(7, len(header_row), 3):
                    date_raw = date_row[col] if col < len(date_row) else ""
                    if date_raw == "":
                        continue
                    date_str = to_date_string(date_raw)
                    if date_str:
                        all_date_cols.append((date_str, col))

                by_month: dict[str, list[tuple[str, int]]] = {}
                for date_str, col in all_date_cols:
                    by_month.setdefault(date_str[0:7], []).append((date_str, col))

                # The real daily block is the month with more than one distinct day
                # (single-day months are the per-month placeholder artifact). If two
                # months both look like real daily data, the "pick the first" heuristic
                # would silently drop a whole month — fail loud instead so the file can
                # be split rather than half-imported without warning.
                multi_day_months = [cols for cols in by_month.values() if len(cols) > 1]
                if len(multi_day_months) > 1:
                    months = ", ".join(sorted(cols[0][0][0:7] for cols in multi_day_months))
                    raise ValueError(
                        f'Sheet "{sheet.sheet_name}" has real daily data for more than one month ({months}); '
                        "this importer only supports one reporting month per sheet. "
                        "Split the file by month and re-import."
                    )
                daily_date_cols = multi_day_months[0] if multi_day_months else []

                plan_qty_sum = 0.0
                daily_totals: dict[str, float] = {}

                for r in range(4, len(grid)):
                    row = grid[r]
                    product = (row[2] if len(row) > 2 else "").strip()
                    if not product:
                        continue

                    plan_qty_sum += float(parse_number(row[4] if len(row) > 4 else ""))

                    for date_str, col in daily_date_cols:
                        shift_total = sum(
                            float(parse_number(row[c] if c < len(row) else "")) for c in (col, col + 1, col + 2)
                        )
                        if shift_total > 0:
                            daily_totals[date_str] = daily_totals.get(date_str, 0) + shift_total

                if plan_qty_sum > 0 and daily_date_cols:
                    plan_month = to_month_date(daily_date_cols[0][0])
                    await conn.execute(
                        """
                        insert into production_plans (plant_id, stream, plan_month, planned_qty)
                        values (%s, %s, %s, %s)
                        on conflict (plant_id, stream, plan_month) do update set planned_qty = excluded.planned_qty
                        """,
                        (plant_id, stream, plan_month, js_number_string(plan_qty_sum)),
                    )
                    plans_written += 1

                for date_str, total in daily_totals.items():
                    await conn.execute(
                        _UPSERT_DAILY_OUTPUT,
                        {
                            "plant_id": plant_id,
                            "stream": stream,
                            "output_date": date_str,
                            "actual_qty": js_number_string(total),
                            "import_id": import_id,
                        },
                    )
                    output_rows_written += 1

                sheets_processed += 1

        if sheets_processed == 0:
            return {
                "success": False,
                "message": 'No recognizable plant/stream sheets found (expected plant name in row 2, a "<Stream> (Product Type)" header in row 4).',
            }

        return {
            "success": True,
            "message": f"Processed {sheets_processed} sheet(s): {plans_written} production plan row(s), "
            f"{output_rows_written} daily output row(s).",
        }
    except Exception as error:
        return _failure(error)
