"""REST API. Every money / price field is an integer number of cents."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.api.deps import Services, client_ip, current_user_id, services
from app.api.schemas import Credentials, PlaceOrderIn
from app.core.errors import NotFound, Unprocessable
from app.core.security import create_token
from app.services.audit import run_audit
from app.services.market import INTERVALS
from app.services.orders import PlaceRequest

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ auth

@router.post("/auth/register", status_code=201, tags=["auth"])
async def register(body: Credentials, request: Request, svc: Services = Depends(services)):
    svc.auth_limiter.check(f"auth:{client_ip(request)}")
    user = await svc.accounts.register(body.username, body.password)
    return {"user": user, "access_token": create_token(user["id"], user["username"]), "token_type": "bearer"}


@router.post("/auth/login", tags=["auth"])
async def login(body: Credentials, request: Request, svc: Services = Depends(services)):
    svc.auth_limiter.check(f"auth:{client_ip(request)}")
    user = await svc.accounts.authenticate(body.username, body.password)
    return {"user": user, "access_token": create_token(user["id"], user["username"]), "token_type": "bearer"}


@router.post("/auth/demo", status_code=201, tags=["auth"])
async def demo(request: Request, svc: Services = Depends(services)):
    """One-click demo account (random username, no password shown)."""
    svc.auth_limiter.check(f"auth:{client_ip(request)}", cost=3)
    user, _ = await svc.accounts.register_demo()
    return {"user": user, "access_token": create_token(user["id"], user["username"]), "token_type": "bearer"}


@router.get("/auth/me", tags=["auth"])
async def me(uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return await svc.accounts.user(uid)


# ------------------------------------------------------------------ market data

def _symbol(svc: Services, symbol: str) -> str:
    s = symbol.upper()
    if s not in svc.market.instruments:
        raise NotFound(f"Unknown symbol {symbol}", code="UNKNOWN_SYMBOL")
    return s


@router.get("/instruments", tags=["market"])
async def instruments(svc: Services = Depends(services)):
    await svc.market.refresh_stats()
    return {"simulated": True, "instruments": svc.market.tickers()}


@router.get("/instruments/{symbol}", tags=["market"])
async def instrument(symbol: str, svc: Services = Depends(services)):
    s = _symbol(svc, symbol)
    await svc.market.refresh_stats()
    return svc.market.ticker(s)


@router.get("/instruments/{symbol}/book", tags=["market"])
async def order_book(symbol: str, depth: int = Query(10, ge=1, le=50), svc: Services = Depends(services)):
    return svc.market.book(_symbol(svc, symbol), depth)


@router.get("/instruments/{symbol}/trades", tags=["market"])
async def public_trades(symbol: str, limit: int = Query(50, ge=1, le=500), svc: Services = Depends(services)):
    return await svc.market.recent_trades(_symbol(svc, symbol), limit)


@router.get("/instruments/{symbol}/candles", tags=["market"])
async def candles(symbol: str, interval: str = Query("1m"), limit: int = Query(120, ge=1, le=1000),
                  svc: Services = Depends(services)):
    if interval not in INTERVALS:
        raise Unprocessable(f"interval must be one of {sorted(INTERVALS)}", code="INVALID_INTERVAL")
    return await svc.market.candles(_symbol(svc, symbol), interval, limit)


# ------------------------------------------------------------------ orders

@router.post("/orders", status_code=201, tags=["orders"])
async def place_order(body: PlaceOrderIn, response: Response, uid: int = Depends(current_user_id),
                      idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                      svc: Services = Depends(services)):
    svc.order_limiter.check(f"order:{uid}")
    coid = body.client_order_id or idempotency_key
    if coid is not None and (len(coid) > 64 or not coid.strip()):
        raise Unprocessable("Idempotency key must be 1-64 characters", code="INVALID_IDEMPOTENCY_KEY")
    req = PlaceRequest(symbol=body.symbol.upper(), side=body.side, order_type=body.order_type, qty=body.qty,
                       price=body.price_cents, tif=body.tif, client_order_id=coid)
    order, replayed = await svc.orders.place(uid, req)
    if replayed:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    return order


@router.get("/orders", tags=["orders"])
async def list_orders(status: Literal["open", "closed", "all"] = "all", symbol: str | None = None,
                      limit: int = Query(100, ge=1, le=500), before_id: int | None = None,
                      uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return await svc.orders.list(uid, status=status, symbol=symbol.upper() if symbol else None, limit=limit,
                                 before_id=before_id)


@router.get("/orders/{order_id}", tags=["orders"])
async def get_order(order_id: int, uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return await svc.orders.get(uid, order_id)


@router.delete("/orders/{order_id}", tags=["orders"])
async def cancel_order(order_id: int, uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    svc.order_limiter.check(f"order:{uid}")
    return await svc.orders.cancel(uid, order_id)


# ------------------------------------------------------------------ portfolio / account

@router.get("/trades/me", tags=["portfolio"])
async def my_trades(limit: int = Query(100, ge=1, le=500), symbol: str | None = None,
                    uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return await svc.accounts.my_trades(uid, limit, symbol.upper() if symbol else None)


@router.get("/portfolio", tags=["portfolio"])
async def portfolio(uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    prices = {s: svc.market.last_price.get(s, i["reference_price"]) for s, i in svc.market.instruments.items()}
    return await svc.accounts.portfolio(uid, prices)


@router.get("/account", tags=["account"])
async def account(uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return {"user": await svc.accounts.user(uid), **await svc.accounts.account(uid)}


@router.get("/account/ledger", tags=["account"])
async def ledger(limit: int = Query(100, ge=1, le=500), before_id: int | None = None,
                 uid: int = Depends(current_user_id), svc: Services = Depends(services)):
    return await svc.accounts.ledger(uid, limit, before_id)


# ------------------------------------------------------------------ system

@router.get("/system/audit", tags=["system"])
async def audit(request: Request, svc: Services = Depends(services)):
    """Runs the consistency checks (cash/share conservation, locked balances,
    engine book == database open orders)."""
    svc.auth_limiter.check(f"audit:{client_ip(request)}")
    return await run_audit(request.app.state.db, svc.gw)


@router.get("/system/status", tags=["system"])
async def status(svc: Services = Depends(services)):
    return {
        "engine": "tradecore_engine (C++20 via pybind11)",
        "symbols": sorted(svc.market.instruments),
        "halted": sorted(svc.orders.halted),
        "resting_orders": {s: svc.gw.book(s, 1).order_count for s in svc.market.instruments},
        "websocket_connections": svc.hub.connection_count,
        "simulator": bool(svc.simulator and getattr(svc.simulator, "running", False)),
    }
