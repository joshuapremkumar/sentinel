from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = "agent-1"
    symbol: str
    side: Literal["buy", "sell"]
    notional_usd: float = Field(gt=0)
    order_type: Literal["market", "limit"] = "limit"
    limit_price: Optional[float] = None
    rationale: str = ""
    # Evidence the agent used: [{"url": ..., "text": ...}]. Treated as UNTRUSTED.
    sources: list[dict] = []
    # --- TOCTOU / provenance metadata (optional for raw agent orders) ---
    state_hash: Optional[str] = None
    state: Optional[dict[str, Any]] = None
    state_ts: Optional[float] = None
    plan_id: Optional[str] = None
    slice_index: int = 0
    slice_count: int = 1
    risk_reducing: Optional[bool] = None
    hhi_delta: Optional[float] = None
    prompt_hash: Optional[str] = None
    model_id: Optional[str] = None
    human_approval_ts: Optional[float] = None


class Snapshot(BaseModel):
    symbol: str
    mid: float
    spread_bps: float
    depth_usd: float
    regime: str = "normal"
