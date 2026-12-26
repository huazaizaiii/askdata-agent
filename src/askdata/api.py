import json
import logging
import time
from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from .service import runtime, Ask, ROOT
from .harness.contracts import Rejected, Stopped
from .semantic.catalog import CATALOG


def create_app(provider=runtime):
    @asynccontextmanager
    async def lifespan(app):
        async with provider() as service:
            app.state.service = service
            yield

    api = FastAPI(title="AskData", version="2.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    active = 0

    @api.middleware("http")
    async def protect(req: Request, call_next):
        nonlocal active
        req.state.id = uuid4().hex
        start = time.monotonic()
        is_ask = req.url.path == "/api/ask"
        if is_ask:
            active += 1
        try:
            if is_ask:
                if active > 8:
                    raise Stopped("请求过多。", 429)
                if req.headers.get("origin") and req.headers["origin"] != str(req.base_url).rstrip(
                    "/"
                ):
                    raise Stopped("禁止跨站请求。", 403)
                if req.method == "POST":
                    if (
                        req.headers.get("content-type", "").split(";")[0].strip()
                        != "application/json"
                    ):
                        raise Stopped("需要 JSON 请求。", 415)
                    if (
                        "transfer-encoding" in req.headers
                        or not req.headers.get("content-length", "").isdigit()
                    ):
                        raise Stopped("请提供正文长度。", 411)
                    if int(req.headers["content-length"]) > 8192:
                        raise Stopped("请求过大。", 413)
            response = await call_next(req)
        except Stopped as exc:
            response = JSONResponse({"id": req.state.id, "error": str(exc)}, status_code=exc.status)
        except Exception:
            logging.getLogger("uvicorn.error").error("AskData request failed id=%s", req.state.id)
            response = JSONResponse(
                {"id": req.state.id, "error": "服务异常，请按请求 ID 排查。"}, status_code=500
            )
        finally:
            if is_ask:
                active -= 1
        response.headers.update(
            {
                "X-Request-Id": req.state.id,
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            }
        )
        if is_ask:
            logging.getLogger("uvicorn.error").info(
                json.dumps(
                    dict(
                        id=req.state.id,
                        status=response.status_code,
                        ms=round((time.monotonic() - start) * 1000),
                    )
                )
            )
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse(
            {"id": req.state.id, "error": "请求字段有误，请提交有效问题和可选的上一轮计划。"},
            status_code=400,
        )

    @api.get("/healthz")
    async def health():
        return {"status": "ok", "version": "2.0", "mode": api.state.service.mode}

    @api.get("/api/catalog")
    async def catalog():
        service = api.state.service
        return dict(catalog=CATALOG, range=service.store.coverage, mode=service.mode)

    @api.post("/api/ask")
    async def ask(req: Request, body: Ask):
        try:
            return {"id": req.state.id, **await api.state.service.ask(body)}
        except (Stopped, Rejected) as exc:
            return JSONResponse(
                {"id": req.state.id, "error": str(exc), "trace": getattr(exc, "trace", [])},
                status_code=getattr(exc, "status", 422),
            )

    @api.get("/", include_in_schema=False)
    @api.get("/app.js", include_in_schema=False)
    @api.get("/app.css", include_in_schema=False)
    async def static(req: Request):
        name = {"/": "index.html", "/app.js": "app.js", "/app.css": "app.css"}[req.url.path]
        return FileResponse(ROOT / "public" / name)

    return api


app = create_app()
