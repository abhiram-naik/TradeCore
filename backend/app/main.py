"""FastAPI application factory and lifespan (startup recovery, background loops)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import routes, ws
from app.api.deps import Services
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import RequestContextMiddleware, configure_logging, log
from app.core.ratelimit import TokenBucketLimiter
from app.db.session import make_engine
from app.services.accounts import AccountService
from app.services.engine_gateway import EngineGateway
from app.services.hub import Hub
from app.services.market import MarketData
from app.services.orders import OrderService, SettlementResult
from app.services.simulator import MarketSimulator

logger = logging.getLogger("tradecore")


async def build_services(app: FastAPI, settings: Settings) -> Services:
    db = make_engine(settings.database_url)
    app.state.db = db
    async with db.connect() as conn:
        symbols = [r.symbol for r in (await conn.execute(text(
            "SELECT symbol FROM instruments WHERE is_active ORDER BY symbol"))).all()]
    gw = EngineGateway(symbols)
    hub = Hub()
    market = MarketData(db, gw)
    await market.load()
    dirty: set[str] = set()
    app.state.dirty_books = dirty

    async def on_settled(symbol: str, result: SettlementResult) -> None:
        dirty.add(symbol)
        market.on_trades(symbol, result.trades)
        for t in result.trades:
            hub.publish(f"trades:{symbol}", {"id": t["id"], "symbol": symbol, "price": t["price"], "qty": t["qty"],
                                             "aggressor_side": t["aggressor_side"], "executed_at": t["executed_at"]})
        if hub._user_conns:
            for o in await orders.orders_by_ids(result.touched_orders):
                hub.publish_user(o.pop("user_id"), "order", o)
            for uid, fill in result.fills:
                hub.publish_user(uid, "fill", fill)

    orders = OrderService(db, gw, protection_bps=settings.market_protection_bps, on_settled=on_settled)
    svc = Services(
        gw=gw, orders=orders, accounts=AccountService(db, settings.initial_cash_cents), market=market, hub=hub,
        order_limiter=TokenBucketLimiter(settings.order_rate_per_sec, settings.order_burst),
        auth_limiter=TokenBucketLimiter(settings.auth_rate_per_min / 60.0, int(settings.auth_rate_per_min)),
    )
    await orders.recover_all()
    return svc


async def _book_publisher(app: FastAPI) -> None:
    svc: Services = app.state.services
    while True:
        await asyncio.sleep(0.25)
        dirty: set[str] = app.state.dirty_books
        for s in list(dirty):
            dirty.discard(s)
            if svc.hub.has_subscribers(f"book:{s}"):
                svc.hub.publish(f"book:{s}", svc.market.book(s, 15))


async def _ticker_publisher(app: FastAPI) -> None:
    svc: Services = app.state.services
    while True:
        await asyncio.sleep(1.0)
        if svc.hub.has_subscribers("ticker"):
            with contextlib.suppress(Exception):
                await svc.market.refresh_stats()
            svc.hub.publish("ticker", svc.market.tickers())


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = await build_services(app, settings)
        app.state.services = svc
        tasks = [asyncio.create_task(_book_publisher(app)), asyncio.create_task(_ticker_publisher(app))]
        if settings.simulator_enabled:
            sim = MarketSimulator(app.state.db, svc.orders, svc.market, tick=settings.sim_tick_seconds,
                                  seed=settings.sim_seed, retention_hours=settings.retention_hours)
            await sim.ensure_bots()
            svc.simulator = sim
            tasks.append(asyncio.create_task(sim.run()))
        log(logger, logging.INFO, "TradeCore started", symbols=sorted(svc.market.instruments),
            simulator=settings.simulator_enabled)
        try:
            yield
        finally:
            if svc.simulator is not None:
                svc.simulator.stop()
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
            await app.state.db.dispose()

    app = FastAPI(title="TradeCore API", version="1.0.0", lifespan=lifespan,
                  description="Simulated stock exchange. All prices and money are integer cents. "
                              "Nothing here is real money or a real market.")
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(routes.router)
    app.include_router(ws.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True}

    if settings.static_dir and Path(settings.static_dir).is_dir():
        static = Path(settings.static_dir)
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            f = static / path
            if path and f.is_file() and static in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(static / "index.html")

    return app


app = create_app()
