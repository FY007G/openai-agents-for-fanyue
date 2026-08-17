"""HITL (Human-in-the-Loop) infrastructure for tool approval.

When a tool with needs_approval=True is called, the run pauses.
This module stores the pending approval state and provides helpers
for the /chat/approve endpoint to resume the run.

Uses Redis for persistence with in-memory fallback.
"""
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from src.external import redis_client

logger = logging.getLogger(__name__)

_TTL_SECONDS = 3600  # 1 hour TTL for pending approvals


@dataclass
class PendingApproval:
    """A tool approval request waiting for user decision."""

    approval_id: str
    session_id: str
    shop_name: str
    state_json: dict[str, Any]  # serialized RunState
    interruptions: list[dict[str, Any]]  # interruption details
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "approval_id": self.approval_id,
            "session_id": self.session_id,
            "shop_name": self.shop_name,
            "state_json": self.state_json,
            "interruptions": self.interruptions,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PendingApproval":
        return cls(
            approval_id=data["approval_id"],
            session_id=data["session_id"],
            shop_name=data.get("shop_name", ""),
            state_json=data["state_json"],
            interruptions=data["interruptions"],
            created_at=data.get("created_at", time.time()),
        )


# In-memory fallback store (used when Redis is unavailable)
_pending_approvals: dict[str, PendingApproval] = {}


def _redis_key(shop_name: str, approval_id: str) -> str:
    return f"salesagent:{shop_name}:approval:{approval_id}"


async def store_pending_approval(
    shop_name: str,
    approval_id: str,
    session_id: str,
    state_json: dict[str, Any],
    interruptions: list[dict[str, Any]],
) -> PendingApproval:
    """Store a pending approval and return the record."""
    pa = PendingApproval(
        shop_name=shop_name,
        approval_id=approval_id,
        session_id=session_id,
        state_json=state_json,
        interruptions=interruptions,
    )

    # Try Redis first
    await redis_client.set_json(
        _redis_key(shop_name, approval_id),
        pa.to_dict(),
        ttl=_TTL_SECONDS,
    )

    # Also keep in-memory as fallback
    _pending_approvals[approval_id] = pa

    logger.info(f"[HITL] Stored pending approval: {approval_id} for session {session_id}")
    return pa


async def load_pending_approval(shop_name: str, approval_id: str) -> PendingApproval | None:
    """Load a pending approval by ID."""
    # Try in-memory first (fastest, always available)
    pa = _pending_approvals.get(approval_id)
    if pa:
        return pa

    # Try Redis
    data = await redis_client.get_json(_redis_key(shop_name, approval_id))
    if data:
        try:
            return PendingApproval.from_dict(data)
        except (KeyError, TypeError) as e:
            logger.warning(f"[HITL] Failed to deserialize approval {approval_id}: {e}")

    return None


async def remove_pending_approval(shop_name: str, approval_id: str) -> None:
    """Remove a pending approval after it's been resolved."""
    _pending_approvals.pop(approval_id, None)
    await redis_client.delete(_redis_key(shop_name, approval_id))


async def cleanup_expired_approvals(max_age_seconds: int = _TTL_SECONDS) -> int:
    """Remove approvals older than max_age_seconds. Returns count removed.

    Note: Redis TTL handles expiry automatically; this only cleans up
    the in-memory fallback store.
    """
    now = time.time()
    expired = [
        aid for aid, pa in _pending_approvals.items()
        if now - pa.created_at > max_age_seconds
    ]
    for aid in expired:
        del _pending_approvals[aid]
    if expired:
        logger.info(f"[HITL] Cleaned up {len(expired)} expired approval(s)")
    return len(expired)
