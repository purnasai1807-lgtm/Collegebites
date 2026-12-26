"""Pydantic input validation schemas for Custom Dynamic UPI QR endpoints."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class CustomQRAddonIn(BaseModel):
    addon_id: UUID
    quantity: int = Field(default=1, ge=1, le=10)


class CustomQRDirectItemIn(BaseModel):
    food_item_id: UUID
    variant_id: Optional[UUID] = None
    quantity: int = Field(default=1, ge=1, le=50)
    spice_level: Optional[str] = Field(default=None, max_length=40)
    sugar_level: Optional[str] = Field(default=None, max_length=40)
    removed_ingredients: list[str] = []
    addons: list[CustomQRAddonIn] = []
    special_instructions: Optional[str] = Field(default=None, max_length=300)


class CustomQRCheckoutRequest(BaseModel):
    canteen_id: UUID
    order_type: str = Field(default="pickup", pattern="^(pickup|dine_in|qr_table)$")
    idempotency_key: Optional[str] = Field(default=None, max_length=120)
    guest_name: Optional[str] = Field(default=None, max_length=160)
    guest_phone: Optional[str] = Field(default=None, max_length=32)
    guest_email: Optional[str] = Field(default=None, max_length=160)
    notes: Optional[str] = Field(default=None, max_length=500)
    use_cart: bool = True
    direct_items: list[CustomQRDirectItemIn] = []
    accepted_policy: bool = True


class CustomQRRefundRequest(BaseModel):
    amount: Optional[Decimal] = Field(default=None, gt=0)
    reason: str = Field(..., min_length=3, max_length=255)


class CustomQRReconcileBatchRequest(BaseModel):
    canteen_id: Optional[UUID] = None
    limit: int = Field(default=100, ge=1, le=500)


class CustomQRSettlementSyncRequest(BaseModel):
    start_date: date
    end_date: date

