from fastapi import Request


def text_param(request: Request, name: str) -> str | None:
    """Query param, with "" treated as absent (as the old `if (param)` checks did)."""
    value = request.query_params.get(name)
    return value or None


def int_param(request: Request, name: str, default: int, *, low: int, high: int | None = None) -> int:
    raw = request.query_params.get(name)
    try:
        value = int(float(raw.strip() or "0")) if raw is not None else default
    except ValueError:
        value = default
    value = max(low, value)
    return min(high, value) if high is not None else value
