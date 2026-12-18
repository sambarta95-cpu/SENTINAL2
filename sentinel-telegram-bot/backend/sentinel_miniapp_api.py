import os
from sentinel_db import SentinelDB
from sentinel_importer import import_bulk_rep_lines, import_telegram_web_json

DEFAULT_CHAT_ID = int(os.getenv("MAIN_GROUP_ID", "-1004292652973"))


def register_aiohttp_routes(app, db: SentinelDB) -> None:
    """Call this if your Mini App server uses aiohttp.web.Application."""
    from aiohttp import web

    def _cid(req) -> int:
        raw = req.query.get("chat_id")
        return int(raw) if raw and raw.lstrip("-").isdigit() else DEFAULT_CHAT_ID

    async def api_today(req):
        return web.json_response(await db.get_today_analytics(_cid(req)))

    async def api_board(req):
        period = req.query.get("period", "all")
        limit = min(100, int(req.query.get("limit", "50")))
        return web.json_response({"period": period, "rows": await db.get_leaderboard(_cid(req), period, limit)})

    async def api_approved(req):
        rows = await db.list_approved(_cid(req))
        for r in rows:
            r["approved_at"] = r["approved_at"].isoformat() if r.get("approved_at") else ""
        return web.json_response({"rows": rows})

    async def api_import_json(req):
        reader = await req.multipart()
        field = await reader.next()
        if not field:
            return web.json_response({"error": "No file uploaded"}, status=400)
        raw_bytes = await field.read()
        result = await import_telegram_web_json(db, raw_bytes, override_chat_id=_cid(req))
        return web.json_response(result)

    async def api_import_rep(req):
        body = await req.json()
        res = await import_bulk_rep_lines(db, _cid(req), body.get("lines", ""))
        return web.json_response(res)

    app.router.add_get("/api/sentinel/today", api_today)
    app.router.add_get("/api/sentinel/leaderboard", api_board)
    app.router.add_get("/api/sentinel/approved", api_approved)
    app.router.add_post("/api/sentinel/import-json", api_import_json)
    app.router.add_post("/api/sentinel/import-rep", api_import_rep)


def create_fastapi_router(db: SentinelDB):
    """Call app.include_router(create_fastapi_router(db)) if your Mini App uses FastAPI."""
    from fastapi import APIRouter, File, UploadFile
    from pydantic import BaseModel

    router = APIRouter(prefix="/api/sentinel", tags=["sentinel"])

    class RepPayload(BaseModel):
        lines: str

    @router.get("/today")
    async def api_today(chat_id: int = DEFAULT_CHAT_ID):
        return await db.get_today_analytics(chat_id)

    @router.get("/leaderboard")
    async def api_board(period: str = "all", limit: int = 50, chat_id: int = DEFAULT_CHAT_ID):
        return {"period": period, "rows": await db.get_leaderboard(chat_id, period, min(100, limit))}

    @router.get("/approved")
    async def api_approved(chat_id: int = DEFAULT_CHAT_ID):
        return {"rows": await db.list_approved(chat_id)}

    @router.post("/import-json")
    async def api_import_json(file: UploadFile = File(...), chat_id: int = DEFAULT_CHAT_ID):
        raw_bytes = await file.read()
        return await import_telegram_web_json(db, raw_bytes, override_chat_id=chat_id)

    @router.post("/import-rep")
    async def api_import_rep(payload: RepPayload, chat_id: int = DEFAULT_CHAT_ID):
        return await import_bulk_rep_lines(db, chat_id, payload.lines)

    return router
