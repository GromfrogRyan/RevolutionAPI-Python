"""Small, synchronous HTTPS client for RevolutionAPI."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from http.client import HTTPException, HTTPSConnection
from typing import Any
from urllib.parse import quote, urlencode

Filters = Mapping[str, str | int | bool]

_HOST = "api.revolutionpos.co.uk"
_EVENT_FIELD = re.compile(r"[A-Za-z0-9_.:-]{1,80}")


def _valid_version(result: dict[str, Any], resource: str) -> bool:
    if resource not in ("products", "stock"):
        return True
    return "version" in result and (result["version"] is None or type(result["version"]) is int)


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

    def list_products(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of published offers including catalogue version."""
        return self._list("products", page, filters)

    def get_product(self, record_id: int) -> dict[str, Any]:
        return self._get("products", record_id)

    def list_sales(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of paid sale lines."""
        return self._list("sales", page, filters)

    def get_sale(self, record_id: int) -> dict[str, Any]:
        return self._get("sales", record_id)

    def list_transactions(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of original paid transactions."""
        return self._list("transactions", page, filters)

    def get_transaction(self, record_id: int) -> dict[str, Any]:
        return self._get("transactions", record_id)

    def list_recipes(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of recipes with ingredients."""
        return self._list("recipes", page, filters)

    def get_recipe(self, record_id: int) -> dict[str, Any]:
        return self._get("recipes", record_id)

    def list_customers(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of shop customers including contact information."""
        return self._list("customers", page, filters)

    def get_customer(self, record_id: int) -> dict[str, Any]:
        return self._get("customers", record_id)

    def list_stock_levels(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of stock levels and availability."""
        return self._list("stock", page, filters)

    def get_stock_level(self, product_id: int) -> dict[str, Any]:
        return self._get("stock", product_id)

    def list_orders(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of orders and item summaries."""
        return self._list("orders", page, filters)

    def get_order(self, record_id: int) -> dict[str, Any]:
        return self._get("orders", record_id)

    def list_promotions(self, page: int = 1, filters: Filters | None = None) -> dict[str, Any]:
        """Fetch one page of promotion rules and effective dates."""
        return self._list("promotions", page, filters)

    def get_promotion(self, record_id: int) -> dict[str, Any]:
        return self._get("promotions", record_id)

    def _get(self, resource: str, record_id: int) -> dict[str, Any]:
        if type(record_id) is not int or record_id < 1:
            raise ValueError("ID must be a positive integer.")
        result = self._request(f"{resource}/{record_id}")
        if not isinstance(result.get("data"), dict) or not _valid_version(result, resource):
            raise RevolutionError("Unexpected record format.")
        return result

    def _list(self, resource: str, page: int, filters: Filters | None) -> dict[str, Any]:
        if type(page) is not int or not 1 <= page <= 100000:
            raise ValueError("Page must be an integer from 1 to 100000.")
        params: dict[str, str | int] = {"page": page}
        if filters is not None:
            if not isinstance(filters, Mapping):
                raise ValueError("Filters must be a mapping.")
            for name, value in filters.items():
                if (
                    not isinstance(name, str) or name == "page"
                    or not re.fullmatch("[a-z][a-z0-9_]*", name)
                    or type(value) not in (str, int, bool)
                ):
                    raise ValueError("Use named filters with text, integer or boolean values. Pass page separately.")
                params[name] = int(value) if isinstance(value, bool) else value
        try:
            query = urlencode(params, quote_via=quote)
        except UnicodeEncodeError:
            raise ValueError("Filters must contain valid Unicode.") from None
        result = self._request(f"{resource}?{query}")
        if (
            type(result.get("page")) is not int
            or result["page"] != page
            or type(result.get("more")) is not bool
            or not isinstance(result.get("data"), list)
            or len(result["data"]) > 50
            or not _valid_version(result, resource)
        ):
            raise RevolutionError("Unexpected page format.")
        return result

    def call_api(
        self, method: str, resource: str, query: Filters | None = None,
        body: dict[str, Any] | None = None, idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Return the entire JSON object for a v1 resource, including sandbox calls."""
        if method not in ("GET", "POST", "PATCH") or not isinstance(resource, str) or not re.fullmatch(
            r"(?:sandbox/)?[a-z][a-z0-9-]*(?:/[1-9][0-9]{0,18})?", resource
        ):
            raise ValueError("Use a supported method and a relative API resource.")
        params: dict[str, str | int] = {}
        if query is not None:
            if not isinstance(query, Mapping):
                raise ValueError("Expected a query mapping.")
            for name, value in query.items():
                if (not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_]*", name)
                        or type(value) not in (str, int, bool)):
                    raise ValueError("Invalid query parameter.")
                params[name] = int(value) if isinstance(value, bool) else value
        if resource == "status" and (method != "GET" or params):
            raise ValueError("Use GET status without parameters.")
        payload = None
        if method == "GET":
            if body is not None or idempotency_key is not None:
                raise ValueError("GET does not take a body or idempotency key.")
        else:
            if not isinstance(body, dict):
                raise ValueError("A JSON object is required.")
            if params:
                raise ValueError("Only GET accepts query parameters.")
            target = resource.removeprefix("sandbox/")
            if idempotency_key is not None or target != "quote":
                if not isinstance(idempotency_key, str) or not re.fullmatch("[A-Za-z0-9_.:-]{8,100}", idempotency_key):
                    raise ValueError("Supply an idempotency key for writes.")
            try:
                payload = json.dumps(body, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()
            except (TypeError, ValueError, RecursionError):
                raise ValueError("Body must be valid JSON.") from None
            if len(payload) > (3145728 if target == "images" else 131072):
                raise ValueError("Request exceeds the body limit.")
        if params:
            resource += "?" + urlencode(params, quote_via=quote)
        return self._request(resource, payload, method, idempotency_key)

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

    def _request(self, path: str, body: bytes | None = None, method: str | None = None,
                 idempotency_key: str | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        if path != "status":
            if not self._key:
                raise ValueError("A shop key is required.")
            headers["Authorization"] = "Bearer " + self._key
        if body is not None:
            headers["Content-Type"] = "application/json"

        # HTTPSConnection checks server certificates and does not follow redirects.
        conn = HTTPSConnection(_HOST, timeout=self._timeout)
        try:
            conn.request(method or ("POST" if body else "GET"), "/v1/" + path, body, headers)
            response = conn.getresponse()
            status = response.status
            if status != 200 and not (body is not None and status in (201, 202)):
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
