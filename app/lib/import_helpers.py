import os
import re
from datetime import date, timedelta
from typing import Any

# Real-world export headers vary in case, spacing, and punctuation from
# whatever exact string we first wrote the importer against (e.g. Thermax's
# actual file says "Mfg.Plant " and "Sales order Number", not "Mfg. Plant"
# and "Sales Order Number"). Comparing on letters+digits only absorbs that
# drift without needing a alias per header.
def _normalize_header_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {_normalize_header_key(k): v for k, v in row.items()}


# Looks up a field by trying each candidate header spelling in order —
# use multiple candidates only when the real header uses different words,
# not just different case/spacing/punctuation (that's handled automatically).
def pick(row: dict[str, Any], *candidates: str) -> Any:
    for candidate in candidates:
        value = row.get(_normalize_header_key(candidate))
        if value is not None and value != "":
            return value
    return None


def normalize_stream(value: Any) -> str:
    v = str(value if value is not None else "").strip().lower()
    if v.startswith("cat"):
        return "cation"
    if v.startswith("an"):
        return "anion"
    if "mixed" in v or v == "mb":
        return "mixed_bed"
    raise ValueError(f'Unrecognized stream: "{value}"')


def js_number_string(n: float) -> str:
    """JS String(number): 12.0 -> "12", 12.5 -> "12.5"."""
    n = float(n)
    # JS switches to exponent form ("1e+21") at 1e21; repr() gives "1e+21" there too.
    return str(int(n)) if n.is_integer() and abs(n) < 1e21 else repr(n)


_LEADING_FLOAT = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def parse_number(value: Any) -> str:
    if value is None or value == "":
        return "0"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return js_number_string(value)
    # parseFloat semantics: leading numeric prefix, else NaN -> "0".
    match = _LEADING_FLOAT.match(str(value).replace(",", "").strip())
    return js_number_string(float(match.group(0))) if match else "0"


# How to read *ambiguous* slash dates — ones where both the day and month
# components are <= 12 (e.g. "05/08/2026"), so the order can't be inferred from
# the values alone. "mdy" = month-first (US), "dmy" = day-first (most of the
# world, incl. India). Unambiguous dates (a component > 12) are auto-detected
# regardless of this setting. The Thermax exports tested so far are Excel's
# US short-date format, so this defaults to "mdy"; set IMPORT_DATE_ORDER=dmy
# if a day-first source ever appears.
SLASH_DATE_ORDER = "dmy" if os.environ.get("IMPORT_DATE_ORDER") == "dmy" else "mdy"

_ISO_DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
_SLASH_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$")


def to_date_string(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()[0:10]
    s = str(value if value is not None else "").strip()
    if not s:
        return ""

    # Year-first / ISO (yyyy-mm-dd or yyyy/mm/dd) — unambiguous, take verbatim.
    iso = _ISO_DATE.match(s)
    if iso:
        return f"{iso.group(1)}-{iso.group(2).zfill(2)}-{iso.group(3).zfill(2)}"

    # Slash dates (d/m/y or m/d/y, 2- or 4-digit year) — the shapes spreadsheet
    # exports use for date cells. Parse the components directly rather than
    # guessing with a generic date parser.
    slash = _SLASH_DATE.match(s)
    if slash:
        a, b = int(slash.group(1)), int(slash.group(2))
        y_raw = slash.group(3)
        year = f"20{y_raw}" if len(y_raw) == 2 else y_raw

        if a > 12 and b <= 12:
            # First value can't be a month → day-first (e.g. 30/08/2026).
            day, month = a, b
        elif b > 12 and a <= 12:
            # Second value can't be a month → month-first (e.g. 08/30/2026).
            month, day = a, b
        elif a <= 12 and b <= 12:
            # Genuinely ambiguous — use the configured order.
            if SLASH_DATE_ORDER == "dmy":
                day, month = a, b
            else:
                month, day = a, b
        else:
            raise ValueError(
                f'Invalid date "{s}": both components exceed 12, so it is neither a valid day/month nor month/day.'
            )
        if month < 1 or month > 12 or day < 1 or day > 31:
            raise ValueError(f'Invalid date "{s}": day or month out of range.')
        return f"{year}-{month:02d}-{day:02d}"

    # Anything else: fail loud rather than silently mis-parsing — a guessed
    # format would store a wrong date with no error, which is worse than
    # rejecting the file. Add an explicit branch above for any new format a
    # real export actually uses.
    raise ValueError(f'Unrecognized date format: "{s}". Expected ISO (yyyy-mm-dd) or slash (d/m/yyyy) dates.')


def to_month_date(value: Any) -> str:
    s = to_date_string(value)
    return f"{s[0:7]}-01" if s else ""


PROVISIONAL_LEAD_TIME_DAYS = 21


def add_days(date_str: str, days: int) -> str:
    return (date.fromisoformat(date_str) + timedelta(days=days)).isoformat()
