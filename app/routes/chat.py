import asyncio
import json
import os

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth import is_authorized, unauthorized
from app.db import fetch_all, num, to_json
from app.lib.capacity import get_capacity_by_stream as get_capacity_by_plant_stream
from app.lib.kpis import (
    get_batches_behind_count,
    get_batches_schedule_summary,
    get_capacity_by_stream,
    get_capacity_utilization,
    get_commitments_aging,
    get_commitments_short_count,
    get_monthly_output_summary,
    get_output_by_plant,
    today_utc,
)
from app.lib.plants import list_plants

# The chat endpoint gathers live dashboard data and asks DeepSeek to answer
# over it. The DeepSeek key never leaves the backend — the frontend proxies
# here with the internal API key, and the browser never sees either secret.
router = APIRouter()

DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
MAX_MESSAGES = 20
MAX_CONTENT_CHARS = 4000


@router.post("/api/chat")
async def chat(request: Request):
    if not is_authorized(request):
        return unauthorized()

    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        return JSONResponse(
            {"error": "Chat is not configured. Set DEEPSEEK_API_KEY on the backend."}, status_code=503
        )

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    raw_messages = payload.get("messages") if isinstance(payload, dict) else None
    messages = (
        [
            {"role": m["role"], "content": m["content"][:MAX_CONTENT_CHARS]}
            for m in raw_messages
            if isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str)
            and m["content"].strip() != ""
        ][-MAX_MESSAGES:]
        if isinstance(raw_messages, list)
        else []
    )

    if not messages:
        return JSONResponse({"error": "No messages provided."}, status_code=400)

    try:
        context = await build_context()
    except Exception as error:
        return JSONResponse({"error": str(error) or "Failed to load dashboard data."}, status_code=500)

    system_prompt = "\n".join(
        [
            "You are the built-in assistant for Resin Ops, an ion-exchange resin",
            "production planning dashboard. Answer questions about the current month's plan",
            "attainment, capacity utilization, manufacturing streams (Cation, Anion, Mixed",
            "Bed), batches, and sales commitments.",
            "",
            "Rules:",
            "- Always reply in English, regardless of the language the question is asked in.",
            "- All output, plan, and capacity quantities are in cubic metres (m³). Always",
            "  use the m³ unit; never report MT, tonnes, or any other unit.",
            "- The DATA includes every batch and every sales commitment individually, plus",
            "  per-plant and per-stream capacity and output. Break figures down by plant,",
            "  stream, product, status or schedule whenever asked — the detail is there.",
            "- Use ONLY the DATA below. Do not invent or estimate numbers.",
            "- If the data does not contain the answer, say so plainly and suggest which",
            "  import or page might have it.",
            "- Be concise and quote the exact figures from the data.",
            "- Percentages and quantities are for the current month unless stated otherwise.",
            "",
            f"DATA (JSON):\n{json.dumps(context, ensure_ascii=False, separators=(',', ':'))}",
        ]
    )

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            res = await client.post(
                f"{DEEPSEEK_BASE_URL}/chat/completions",
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [{"role": "system", "content": system_prompt}, *messages],
                    "temperature": 0.2,
                    "stream": False,
                },
            )

        if res.status_code >= 400:
            raw = res.text
            message = f"DeepSeek request failed ({res.status_code})."
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict) and parsed["error"].get("message"):
                    message = f"DeepSeek: {parsed['error']['message']}"
            except ValueError:
                pass  # non-JSON error body — keep the generic message
            if res.status_code == 402:
                message += " Add credit to the DeepSeek account to enable the assistant."
            return JSONResponse({"error": message, "detail": raw[:500]}, status_code=502)

        data = res.json()
        reply = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if not reply:
            return JSONResponse({"error": "DeepSeek returned an empty response."}, status_code=502)
        return JSONResponse({"reply": reply})
    except Exception as error:
        return JSONResponse({"error": str(error) or "Chat request failed."}, status_code=502)


# Full dataset behind every dashboard tab: the KPI aggregates plus every
# individual batch and sales commitment and the per-plant/stream capacity, so
# the assistant can break figures down by plant, stream, product, status, etc.
async def build_context():
    today = today_utc()
    month_start = today.replace(day=1).isoformat()

    (
        output,
        capacity,
        batches_behind,
        commitments_short,
        capacity_by_stream,
        output_by_plant,
        batches_schedule,
        commitments_aging,
        plant_list,
        capacity_by_plant_stream,
        batch_rows,
        commitment_rows,
    ) = await asyncio.gather(
        get_monthly_output_summary(),
        get_capacity_utilization(),
        get_batches_behind_count(),
        get_commitments_short_count(),
        get_capacity_by_stream(),
        get_output_by_plant(),
        get_batches_schedule_summary(),
        get_commitments_aging(),
        list_plants(),
        get_capacity_by_plant_stream(month_start),
        fetch_all(
            "select b.*, p.code as plant_code from batches b left join plants p on p.id = b.plant_id"
        ),
        fetch_all(
            "select c.*, p.code as plant_code from sales_commitments c left join plants p on p.id = c.mfg_plant_id"
        ),
    )

    def is_behind(b) -> bool:
        if b["actual_completion"]:
            return b["actual_completion"] > b["planned_completion"]
        return b["planned_completion"] < today

    batches = [
        {
            "batch": b["batch_number"],
            "plant": b["plant_code"],
            "stream": b["stream"],
            "plannedQty": num(b["planned_qty"]),
            "actualQty": None if b["actual_qty"] is None else num(b["actual_qty"]),
            "plannedCompletion": b["planned_completion"],
            "actualCompletion": b["actual_completion"],
            "status": b["status"],
            "schedule": "behind" if is_behind(b) else "on_track",
        }
        for b in batch_rows
    ]

    def is_short(c) -> bool:
        return c["required_date"] is not None and c["required_date"] < today and float(c["balance_qty"]) > 0

    # Row-level commitments, but WITHOUT customer names or balance ₹value — those
    # are PII / commercial data and this context is sent to an external API
    # (DeepSeek). Operational fields only, which still answer plant/stream/
    # product/status breakdowns.
    commitments = [
        {
            "order": c["sales_order_number"],
            "orderDate": c["sales_order_date"],
            "requiredDate": c["required_date"],
            "itemCode": c["item_code"],
            "item": c["item_description"],
            "balanceQty": num(c["balance_qty"]),
            "businessGroup": c["business_group"],
            "plant": c["plant_code"],
            "status": "short" if is_short(c) else "on_track",
        }
        for c in commitment_rows
    ]

    return to_json(
        {
            "month": month_start[0:7],
            "today": today.isoformat(),
            "output": output,
            "capacity": capacity,
            "batchesBehind": batches_behind,
            "commitmentsShort": commitments_short,
            "batchesSchedule": batches_schedule,
            "capacityByStream": capacity_by_stream,
            "capacityByPlantStream": capacity_by_plant_stream,
            "outputByPlant": output_by_plant,
            "commitmentsAging": commitments_aging,
            "plants": [{"code": p["code"], "name": p["name"]} for p in plant_list],
            "batches": batches,
            "commitments": commitments,
        }
    )
