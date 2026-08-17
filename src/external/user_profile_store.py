"""User profile persistence — SQLite-backed store for cross-session user data.

Consistent with the project's SQLite session approach.
Stores profile as JSON blob keyed by customer_id (or email as fallback).
"""
import json
import logging
import sqlite3
from typing import Any

logger = logging.getLogger(__name__)

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS user_profiles (
    customer_id TEXT PRIMARY KEY,
    profile_json TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
)
"""


class UserProfileStore:
    """SQLite-backed user profile persistence."""

    def __init__(self, db_path: str = "sessions.db"):
        self._db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(_CREATE_TABLE_SQL)
            conn.commit()

    def _get_conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path)

    async def get_profile(self, customer_id: str) -> dict[str, Any] | None:
        """Load user profile from DB. Returns None if not found."""
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT profile_json FROM user_profiles WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            logger.error(f"[UserProfileStore] Corrupt profile for {customer_id}")
            return None

    async def update_profile(self, customer_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Merge updates into existing profile and persist. Creates profile if needed."""
        existing = await self.get_profile(customer_id) or {}
        merged = _deep_merge(existing, updates)
        await self._upsert(customer_id, merged)
        return merged

    async def upsert_profile(self, customer_id: str, profile: dict[str, Any]) -> dict[str, Any]:
        """Insert or replace the full profile."""
        await self._upsert(customer_id, profile)
        return profile

    async def _upsert(self, customer_id: str, profile: dict[str, Any]) -> None:
        profile_json = json.dumps(profile, ensure_ascii=False)
        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO user_profiles (customer_id, profile_json, updated_at)
                   VALUES (?, ?, datetime('now'))
                   ON CONFLICT(customer_id) DO UPDATE SET
                       profile_json = excluded.profile_json,
                       updated_at = excluded.updated_at
                """,
                (customer_id, profile_json),
            )
            conn.commit()


def _deep_merge(base: dict, updates: dict) -> dict:
    """Recursively merge updates into base dict. Lists are replaced, not appended."""
    result = base.copy()
    for key, value in updates.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
