"""Token cost accounting from `pricing.yaml`."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

from app.llm.provider import LLMResponse

_PRICING_PATH = Path(__file__).with_name("pricing.yaml")
_MILLION = Decimal(1_000_000)


class ModelPrice(BaseModel):
    """USD per million tokens."""

    input: Decimal
    output: Decimal


class PricingTable(BaseModel):
    """Contents of pricing.yaml."""

    models: dict[str, ModelPrice]
    cache_write_multiplier: Decimal
    cache_read_multiplier: Decimal
    fallback: ModelPrice

    def price_for(self, model: str) -> ModelPrice:
        """Price for `model`, matching dated/prefixed variants by prefix."""
        if model in self.models:
            return self.models[model]
        for name, price in self.models.items():
            if model.startswith(name) or model.endswith(name):
                return price
        return self.fallback


@lru_cache
def load_pricing(path: Path = _PRICING_PATH) -> PricingTable:
    """Load and validate the pricing table."""
    return PricingTable.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def cost_usd(response: LLMResponse, pricing: PricingTable | None = None) -> Decimal:
    """Dollar cost of one response, including prompt-cache reads and writes."""
    table = pricing or load_pricing()
    price = table.price_for(response.model)
    input_cost = (
        Decimal(response.input_tokens) * price.input
        + Decimal(response.cache_write_tokens) * price.input * table.cache_write_multiplier
        + Decimal(response.cache_read_tokens) * price.input * table.cache_read_multiplier
    )
    output_cost = Decimal(response.output_tokens) * price.output
    return ((input_cost + output_cost) / _MILLION).quantize(Decimal("0.000001"))
