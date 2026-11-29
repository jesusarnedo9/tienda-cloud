from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrderItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=99)]


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: Annotated[list[OrderItemInput], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique_products(self):
        identifiers = [item.product_id for item in self.items]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Cada producto debe aparecer una sola vez")
        return self


class OrderLine(BaseModel):
    product_id: int
    sku: str
    name: str
    quantity: int
    unit_price: Decimal
    subtotal: Decimal


class OrderResponse(BaseModel):
    id: UUID
    created_at: datetime
    status: Literal["created"]
    currency: str
    total: Decimal
    items: list[OrderLine]
