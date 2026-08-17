"""TrackingClient — async client for 17track API.

17track API v2.2 requires a two-step workflow:
  1. REGISTER the tracking number so 17track starts collecting data
  2. GETTRACKINFO to retrieve the tracking timeline

If you call gettrackinfo without registering first, the number may appear
in "rejected" with no tracking data — especially for new/cold numbers that
17track has never seen before.

For numbers already registered (e.g. previously tracked by other users),
gettrackinfo may return data without a fresh register call, but registering
first is the safe, idempotent approach.
"""
import asyncio
import logging
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

_CONNECTOR_ERRORS = (aiohttp.ClientConnectorError, aiohttp.ClientSSLError, asyncio.TimeoutError)
_MAX_RETRIES = 2
_DEFAULT_TIMEOUT = 15
_DEFAULT_BASE_URL = "https://api.17track.net/track/v2.2"


class TrackingClient:
    """Async 17track API client for shipment tracking.

    Workflow: register → gettrackinfo (two-step, per 17track API spec).
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: int = _DEFAULT_TIMEOUT,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._headers = {
            "17token": api_key,
            "Content-Type": "application/json",
        }

    async def track(self, tracking_number: str) -> dict:
        """Query tracking info for a single tracking number.

        Follows the 17track two-step workflow:
        1. Register the number (idempotent — safe to call repeatedly)
        2. Get tracking info

        Returns:
            {
                "tracking_number": str,
                "carrier": str,
                "status": str,          # e.g. "In Transit", "Delivered"
                "events": [
                    {"time": str, "location": str, "description": str},
                    ...
                ]
            }
        """
        # Step 1: Register the tracking number
        await self._register(tracking_number)

        # Step 2: Retrieve tracking info
        return await self._get_track_info(tracking_number)

    async def _register(self, tracking_number: str) -> None:
        """Register a tracking number with 17track.

        This tells 17track to start collecting tracking data for this number.
        Idempotent — calling it for an already-registered number is safe.
        """
        url = f"{self.base_url}/register"
        body = [{"number": tracking_number}]

        last_err = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as session:
                    async with session.post(
                        url, headers=self._headers, json=body
                    ) as resp:
                        data = await resp.json()
                        if resp.status != 200:
                            raise TrackingAPIError(
                                f"17track register API error {resp.status}: {str(data)[:200]}"
                            )
                        # Check for rejected numbers
                        rejected = data.get("data", {}).get("rejected", [])
                        if rejected:
                            logger.warning(
                                "[TrackingClient] Register rejected for %s: %s",
                                tracking_number, rejected,
                            )
                        else:
                            accepted = data.get("data", {}).get("accepted", [])
                            logger.info(
                                "[TrackingClient] Registered %s: accepted=%s",
                                tracking_number, len(accepted),
                            )
                        return
            except _CONNECTOR_ERRORS as e:
                last_err = e
                if attempt < _MAX_RETRIES:
                    wait = 0.5 * (2 ** attempt)
                    logger.warning(
                        "[TrackingClient] register connection error (attempt %d/%d): %s — retrying in %.1fs",
                        attempt + 1, _MAX_RETRIES + 1, e, wait,
                    )
                    await asyncio.sleep(wait)
                else:
                    raise
        raise last_err  # type: ignore[misc]

    async def _get_track_info(self, tracking_number: str) -> dict:
        """Retrieve tracking timeline for a previously registered number."""
        url = f"{self.base_url}/gettrackinfo"
        body = [{"number": tracking_number}]

        last_err = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as session:
                    async with session.post(
                        url, headers=self._headers, json=body
                    ) as resp:
                        data = await resp.json()
                        if resp.status != 200:
                            raise TrackingAPIError(
                                f"17track gettrackinfo API error {resp.status}: {str(data)[:200]}"
                            )
                        return _parse_tracking_response(tracking_number, data)
            except _CONNECTOR_ERRORS as e:
                last_err = e
                if attempt < _MAX_RETRIES:
                    wait = 0.5 * (2 ** attempt)
                    logger.warning(
                        "[TrackingClient] gettrackinfo connection error (attempt %d/%d): %s — retrying in %.1fs",
                        attempt + 1, _MAX_RETRIES + 1, e, wait,
                    )
                    await asyncio.sleep(wait)
                else:
                    raise
        raise last_err  # type: ignore[misc]


def _parse_tracking_response(tracking_number: str, data: dict) -> dict:
    """Parse 17track API response into a structured dict.

    Supports two response formats:
    - New format: accepted item has "track_info" key (with latest_status, tracking.providers)
    - Legacy format: accepted item has "track" key (with z0, z4, z8 fields)
    """
    result: dict[str, Any] = {
        "tracking_number": tracking_number,
        "carrier": "Unknown",
        "status": "Unknown",
        "events": [],
    }

    _STATUS_MAP = {
        0: "Pending",
        1: "Not Found",
        2: "In Transit",
        3: "Expired",
        4: "Delivered",
        5: "Returned",
        6: "Exception",
    }

    try:
        code = data.get("code", -1)
        if code != 0:
            result["status"] = f"API Error (code: {code})"
            return result

        accepted = data.get("data", {}).get("accepted", [])
        if not accepted:
            rejected = data.get("data", {}).get("rejected", [])
            if rejected:
                err_info = rejected[0].get("error", {})
                err_code = err_info.get("code", "unknown")
                result["status"] = f"Rejected (error code: {err_code})"
            else:
                result["status"] = "Not Found"
            return result

        item = accepted[0]

        # ── New format: track_info ──────────────────────────────────────────
        if "track_info" in item:
            info = item["track_info"]
            # Status
            latest = info.get("latest_status", {})
            status_str = latest.get("status", "")
            if status_str:
                result["status"] = status_str
            # Carrier
            providers = info.get("tracking", {}).get("providers", [])
            if providers:
                provider_info = providers[0].get("provider", {})
                result["carrier"] = provider_info.get("name", "Unknown")
                # Events from first provider
                raw_events = providers[0].get("events", [])
                events = []
                for ev in raw_events:
                    events.append({
                        "time": ev.get("time", ""),
                        "location": ev.get("location", ""),
                        "description": ev.get("description", ""),
                    })
                result["events"] = events
            return result

        # ── Legacy format: track (z-fields) ────────────────────────────────
        track_data = item.get("track", {})
        result["carrier"] = track_data.get("z4", "Unknown")
        status_code = track_data.get("z8", 0)
        result["status"] = _STATUS_MAP.get(status_code, "Unknown")
        raw_events = track_data.get("z0", [])
        events = []
        for ev in raw_events:
            if len(ev) >= 3:
                events.append({
                    "time": ev[0] or "",
                    "location": ev[1] or "",
                    "description": ev[2] or "",
                })
        result["events"] = events

    except Exception as e:
        logger.error(f"[TrackingClient] Failed to parse 17track response: {e}")
        result["status"] = f"Parse Error: {str(e)[:100]}"

    return result


class TrackingAPIError(Exception):
    """17track API error."""
    pass
