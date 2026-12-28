import time
from fastapi import BackgroundTasks

SCAN_STATE = {
    "running": False,
    "pct": 0,
    "message": "Ожидание запуска",
    "top_5": [],
    "updated_at": 0,
}


async def _run_scan_job(send_tg: bool = True) -> None:
    SCAN_STATE.update({
        "running": True,
        "pct": 5,
        "message": "Старт сканирования...",
        "updated_at": time.time(),
    })

    def on_progress(pct: int, msg: str) -> None:
        SCAN_STATE.update({"pct": pct, "message": msg, "updated_at": time.time()})

    try:
        best = await scan_best_setup(
            tf_base="1h",
            tf_htf="4h",
            progress_cb=on_progress,
            concurrency=6,
            market_limit=120,
            allow_candidate_fallback=True,
        )
        top_5 = (best or {}).get("top_5") or []
        if send_tg and best and BOT_TOKEN and CHAT_ID:
            await dispatch_best_signal(BOT_TOKEN, CHAT_ID, best)
        SCAN_STATE.update({
            "running": False,
            "pct": 100,
            "top_5": top_5,
            "message": f"Лидер: {top_5[0]['symbol']} ({top_5[0]['confidence']}%)" if top_5 else "Сетапов нет",
            "updated_at": time.time(),
        })
    except Exception as exc:
        SCAN_STATE.update({
            "running": False,
            "pct": 100,
            "message": f"Ошибка: {exc}",
            "updated_at": time.time(),
        })


@app.post("/api/scan", status_code=202)
async def api_scan_async(background_tasks: BackgroundTasks, send_tg: bool = True):
    if SCAN_STATE["running"]:
        return {"started": False, "running": True, **SCAN_STATE}
    background_tasks.add_task(_run_scan_job, send_tg)
    return {"started": True, "running": True, **SCAN_STATE}


@app.get("/api/scan/status")
async def api_scan_status():
    return SCAN_STATE
