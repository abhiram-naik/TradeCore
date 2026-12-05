"""Shared request dependencies: services container, auth, rate limits."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import Unauthorized
from app.core.ratelimit import TokenBucketLimiter
from app.core.security import decode_token
from app.services.accounts import AccountService
from app.services.engine_gateway import EngineGateway
from app.services.hub import Hub
from app.services.market import MarketData
from app.services.orders import OrderService


@dataclass
class Services:
    gw: EngineGateway
    orders: OrderService
    accounts: AccountService
    market: MarketData
    hub: Hub
    order_limiter: TokenBucketLimiter
    auth_limiter: TokenBucketLimiter
    simulator: object | None = None


def services(request: Request) -> Services:
    return request.app.state.services


_bearer = HTTPBearer(auto_error=False)


async def current_user_id(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> int:
    if creds is None or creds.scheme.lower() != "bearer":
        raise Unauthorized("Missing bearer token")
    return decode_token(creds.credentials)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
