"""Pydantic request models. All prices and money are integer cents."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)


class PlaceOrderIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=8)
    side: Literal["BUY", "SELL"]
    order_type: Literal["LIMIT", "MARKET"]
    qty: int = Field(gt=0, le=1_000_000, description="Whole shares")
    price_cents: int | None = Field(default=None, gt=0, le=100_000_000,
                                    description="Limit price in cents (LIMIT orders only)")
    tif: Literal["GTC", "IOC"] = "GTC"
    client_order_id: str | None = Field(default=None, min_length=1, max_length=64,
                                        pattern=r"^[A-Za-z0-9_.:-]+$",
                                        description="Idempotency key; also accepted as Idempotency-Key header")
