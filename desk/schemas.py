from typing import Literal
from pydantic import BaseModel, Field, field_validator

IntentType = Literal["order", "status", "complaint", "return", "other"]


class LineItem(BaseModel):
    sku: str | None = Field(
        default=None,
        description="Exact product SKU ONLY if explicitly stated in the email; otherwise null. Never guess a SKU.",
    )
    description: str = Field(
        min_length=1,
        description="Product name or description from the email.",
    )
    quantity: float = Field(
        gt=0,
        description="Numeric quantity requested (must be greater than 0).",
    )
    unit: str = Field(
        default="each",
        min_length=1,
        description="Unit of measure (e.g., box, case, pair, roll, gallon, each).",
    )


class OrderRequest(BaseModel):
    customer: str = Field(
        min_length=1,
        description="Customer company name or sender name/email.",
    )
    primary_intent: IntentType = Field(
        description="Main purpose of the email: order, status, complaint, return, or other.",
    )
    secondary_intents: list[IntentType] = Field(
        default_factory=list,
        description="Any additional intents present in a multi-intent email (excluding primary_intent).",
    )
    line_items: list[LineItem] = Field(
        default_factory=list,
        description="Extracted order/return/complaint product line items. Empty if none mentioned.",
    )
    requested_date: str | None = Field(
        default=None,
        description="Requested delivery date or timeframe as stated (e.g., '2026-12-04', 'Friday, Dec 4', 'next Monday'), or null if not stated.",
    )
    urgency: Literal["urgent", "normal"] = Field(
        default="normal",
        description="'urgent' if the email mentions urgent, ASAP, rush, today, overnight, or line stalled; otherwise 'normal'.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Model confidence score between 0.0 and 1.0 in the accuracy of this extraction.",
    )

    @field_validator("secondary_intents")
    @classmethod
    def deduplicate_secondary_intents(cls, v: list[IntentType], info) -> list[IntentType]:
        primary = info.data.get("primary_intent")
        seen = set()
        cleaned = []
        for intent in v:
            if intent != primary and intent not in seen:
                seen.add(intent)
                cleaned.append(intent)
        return cleaned