"""Small, synchronous HTTPS client for RevolutionAPI."""

from __future__ import annotations

import json
import re
from http.client import HTTPException, HTTPSConnection
from typing import Any

_HOST = "api.revolutionpos.co.uk"
_EVENT_FIELD = re.compile(r"[A-Za-z0-9_.:-]{1,80}")


def _check_depth(value: Any, depth: int = 1) -> None:
    # HQ decodes at depth 24 and one container is the event envelope.
    if isinstance(value, (dict, list, tuple)):
        if depth > 22:
            raise ValueError("Event data exceeds 22 levels of nesting.")
        for child in value.values() if isinstance(value, dict) else value:
            _check_depth(child, depth + 1)


class RevolutionError(Exception):
    """API failure with optional HTTP status and retry delay in seconds."""

    def __init__(self, message: str, status: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class Client:
    """Use a separate Client per shop. The timeout is in seconds per socket operation."""

    def __init__(self, key: str | None = None, *, timeout: float = 10):
        if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key)):
            raise ValueError("Expected a non-empty shop key without whitespace.")
        if type(timeout) not in (int, float) or not 0 < timeout <= 86400:
            raise ValueError("Expected a positive timeout of at most 86400 seconds.")
        self._key = key
        self._timeout = timeout

    def get_status(self) -> dict[str, Any]:
        """Return the public service and version without sending a key."""
        result = self._request("status")
        if result.get("service") != "RevolutionAPI" or type(result.get("version")) is not int or result["version"] != 1:
            raise RevolutionError("Unexpected service status.")
        return result

    def list_products(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of published offers including catalogue version."""
        return self._list("products", page)

    def list_sales(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of paid sale lines."""
        return self._list("sales", page)

    def list_transactions(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of original paid transactions."""
        return self._list("transactions", page)

    def list_recipes(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of recipes with ingredients."""
        return self._list("recipes", page)

    def list_customers(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of shop customers including contact information."""
        return self._list("customers", page)

    def list_stock_levels(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of stock levels and availability."""
        return self._list("stock", page)

    def list_orders(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of orders and item summaries."""
        return self._list("orders", page)

    def list_promotions(self, page: int = 1) -> dict[str, Any]:
        """Fetch one page of promotion rules and effective dates."""
        return self._list("promotions", page)

    def _list(self, resource: str, page: int) -> dict[str, Any]:
        if type(page) is not int or not 1 <= page <= 100000:
            raise ValueError("Page must be an integer from 1 to 100000.")
        result = self._request(f"{resource}?page={page}")
        if (
            type(result.get("page")) is not int
            or result["page"] != page
            or type(result.get("more")) is not bool
            or not isinstance(result.get("data"), list)
            or len(result["data"]) > 50
            or (resource in ("products", "stock") and (
                "version" not in result or
                (result["version"] is not None and type(result["version"]) is not int)
            ))
        ):
            raise RevolutionError("Unexpected page format.")
        return result

    def submit_event(
        self, event_id: str, event_type: str, data: dict[str, Any] | list[Any]
    ) -> dict[str, Any]:
        """Submit an incoming event. Keep the same ID if retrying this event."""
        if not all(isinstance(v, str) and _EVENT_FIELD.fullmatch(v) for v in (event_id, event_type)):
            raise ValueError("Expected a valid event ID and type.")
        if not isinstance(data, (dict, list)):
            raise ValueError("Event data must be a JSON object or array.")
        try:
            body = json.dumps(
                {"id": event_id, "type": event_type, "data": data},
                allow_nan=False, ensure_ascii=False, separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Event data must be valid JSON.") from None
        if len(body) > 16384:
            raise ValueError("Event exceeds the 16384-byte request limit.")
        _check_depth(data)
        result = self._request("webhooks", body)
        if result.get("status") not in ("received", "duplicate"):
            raise RevolutionError("Unexpected event acknowledgement.")
        return result

    def _request(self, path: str, body: bytes | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if path != "status":
            if not self._key:
                raise ValueError("A shop key is required.")
            headers["Authorization"] = "Bearer " + self._key
        if body is not None:
            headers["Content-Type"] = "application/json"

        # HTTPSConnection checks server certificates and does not follow redirects.
        conn = HTTPSConnection(_HOST, timeout=self._timeout)
        try:
            conn.request("POST" if body else "GET", "/v1/" + path, body, headers)
            response = conn.getresponse()
            status = response.status
            if status != 200 and not (body is not None and status == 202):
                wait = response.getheader("Retry-After") or ""
                delay = int(wait) if re.fullmatch(r"[0-9]{1,10}", wait) else None
                raise RevolutionError(f"RevolutionAPI returned HTTP {status}", status, delay or None)
            payload = response.read()
        except (OSError, HTTPException):
            raise RevolutionError("RevolutionAPI request failed or timed out.") from None
        finally:
            conn.close()
        try:
            result = json.loads(payload)
        except (ValueError, RecursionError):
            raise RevolutionError("Could not read RevolutionAPI JSON response.", status) from None
        if not isinstance(result, dict):
            raise RevolutionError("Unexpected response.", status)
        return result
