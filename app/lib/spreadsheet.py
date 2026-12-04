import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from python_calamine import CalamineWorkbook

from app.lib.import_helpers import js_number_string

# Accepts the same uploads the frontend allows (.xlsx, .xls, .csv). Every cell
# comes back as text, the way the old SheetJS parser (raw: false) returned
# them: numbers as plain digits, booleans as TRUE/FALSE, date cells as
# yyyy-mm-dd, and empty cells as "".


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return js_number_string(value)
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return str(value)


def _read_sheets(data: bytes) -> list[tuple[str, list[list[str]]]]:
    # Sniff the content rather than trusting the file name: zip = xlsx,
    # OLE2 = legacy xls, anything else is treated as CSV text.
    if data[:4] == b"PK\x03\x04" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        workbook = CalamineWorkbook.from_filelike(io.BytesIO(data))
        sheets = []
        for name in workbook.sheet_names:
            rows = workbook.get_sheet_by_name(name).to_python(skip_empty_area=True)
            sheets.append((name, [[_cell_text(v) for v in row] for row in rows]))
        return sheets

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = list(csv.reader(io.StringIO(text)))
    width = max((len(r) for r in rows), default=0)
    return [("Sheet1", [r + [""] * (width - len(r)) for r in rows])]


def _dedupe_headers(header_row: list[str]) -> list[str]:
    # SheetJS naming: blank headers become __EMPTY, __EMPTY_1, …; repeated
    # headers become Name, Name_1, Name_2, …
    seen: dict[str, int] = {}
    headers = []
    for raw in header_row:
        base = raw if raw != "" else "__EMPTY"
        if base in seen:
            seen[base] += 1
            name = f"{base}_{seen[base]}"
        else:
            seen[base] = 0
            name = base
        headers.append(name)
    return headers


def parse_spreadsheet(data: bytes) -> list[dict[str, str]]:
    """First sheet as header-row + data-row records; blank rows are skipped."""
    sheets = _read_sheets(data)
    if not sheets or not sheets[0][1]:
        return []
    grid = sheets[0][1]
    headers = _dedupe_headers(grid[0])
    records = []
    for row in grid[1:]:
        if all(v == "" for v in row):
            continue
        padded = row + [""] * (len(headers) - len(row))
        records.append(dict(zip(headers, padded)))
    return records


# Raw row/column grid access for sheets that aren't a simple header-row +
# data-rows table (e.g. Thermax's Planning-Capacity Master, which is a wide
# pivot with plant name and section headers at fixed cell positions). One
# grid per sheet in the workbook, in sheet order.
@dataclass
class SheetGrid:
    sheet_name: str
    grid: list[list[str]]


def parse_workbook_grids(data: bytes) -> list[SheetGrid]:
    return [SheetGrid(name, grid) for name, grid in _read_sheets(data)]
