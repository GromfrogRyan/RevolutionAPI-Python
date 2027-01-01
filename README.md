# RevolutionAPI for Python

Read shop data and submit events from Python 3.10 or later using the standard library.

[RevolutionAPI Documentation](https://api.revolutionpos.co.uk/docs) · [OpenAPI Contract](https://api.revolutionpos.co.uk/openapi.json) · [Source](https://github.com/GromfrogRyan/RevolutionAPI-Python)

## Get Started

Install the release from GitHub in your virtual environment. Git must have access to the repository.

```sh
python -m pip install 'git+https://github.com/GromfrogRyan/RevolutionAPI-Python.git@v1.3.0'
```

Check the public service first. This call never sends a key.

```python
from revolution_api import Client

print(Client().get_status())
```

In HQ, select your shop and open **Integrations → RevolutionAPI → New API Key**. Choose **Read Products** and set `REVOLUTION_KEY` through your server's secret manager. Keep keys out of client applications, source control and logs. Shop queries read live records and count towards the shop allowance.

## Read Products

```python
import os
from revolution_api import Client, RevolutionError

api = Client(os.environ["REVOLUTION_KEY"], timeout=10)
try:
    result = api.list_products(1)
    print(len(result["data"]), result["more"], result["version"])
except RevolutionError as error:
    print(error.status, error.retry_after)
```

## Query Categories and Try a Sandbox Write

Reuse the authenticated client above with the categories and sandbox permissions. The first call reads real category IDs and names with pagination totals. The second creates a fictional customer in the key's sandbox. To use sample data throughout, change `categories` to `sandbox/categories` in the first call.

```python
categories = api.call_api("GET", "categories", {"fields": "id,name", "meta": "true"})
created = api.call_api("POST", "sandbox/customers", {}, {"name": "Example"}, "customer-041")
```

Pass a path relative to `/v1/`, such as `products/42`. GET accepts unencoded query values. Use `page` and `per_page` to paginate, `sort` with `order` for sorting and comma-separated `fields` or `ids` to select records. For products, `include=stock,images,promotions` needs the corresponding permissions on live data. The response preserves the full JSON envelope. See the [operation list](sdk.json) and [API documentation](https://api.revolutionpos.co.uk/docs) for supported parameters.

For POST and PATCH, leave the query empty and send a JSON object. Give each new write a unique `Idempotency-Key` of 8–100 ASCII letters, digits or `._:-`. Retry the same path and method with the same key and identical JSON bytes. Reusing the key for a different request returns HTTP 409. The JSON limit is 128 KiB, or 3 MiB for image uploads including base64. Quotes require no idempotency key. Keep using the event helper for incoming events.

## Find Records in v1.3.0

Pass filters as a dictionary after the page number. The page argument still defaults to 1. Use the same client as above and replace the sample filters with values from your shop.

```python
matches = api.list_products(1, {
    "q": "Flat White", "sku": "COFFEE-FW",
    "classification_id": 7, "min_price_pence": 200,
})
if matches["data"]:
    product = api.get_product(matches["data"][0]["id"])
    print(product["data"]["price_pence"], "pence")
```

The API checks which filters each resource accepts. Pass raw values and let the SDK encode them. Use `per_page` to request 1–50 records and keep `page` separate from the filters. Read `data` and increment `page` while `more` is true, up to page 100000. Keep filters unchanged between pages. If `version` changes during a product or stock import, restart at page 1.

With the `stock` permission, use `api.list_stock_levels(1, {"out_of_stock": True})` to find products that cannot fulfil their smallest selling option. The single stock lookup takes a product ID. Other single reads use the positive integer `id` from the matching list.

## Operations

Each single read returns one record in `data`. Product and stock responses include the catalogue `version`. A request for a missing record or one outside the shop returns HTTP 404.

| List | Single Record | Shop Scope |
| --- | --- | --- |
| `list_products(page, filters)` | `get_product(record_id)` | `products` |
| `list_sales(page, filters)` | `get_sale(record_id)` | `sales` |
| `list_transactions(page, filters)` | `get_transaction(record_id)` | `transactions` |
| `list_recipes(page, filters)` | `get_recipe(record_id)` | `recipes` |
| `list_customers(page, filters)` | `get_customer(record_id)` | `customers` |
| `list_stock_levels(page, filters)` | `get_stock_level(product_id)` | `stock` |
| `list_orders(page, filters)` | `get_order(record_id)` | `orders` |
| `list_promotions(page, filters)` | `get_promotion(record_id)` | `promotions` |

`get_status()` is public. `submit_event(event_id, event_type, data)` requires `incoming` and returns a status of `received` or `duplicate`.

### Read the Results

- Products include published selling options, modifiers and declarations when available. Prices are in pence. A missing or null allergen declaration means unknown.
- Sales are original paid lines before refund adjustments. Transactions cover paid orders with separate tips. Orders include item details and an optional customer ID.
- Customer responses can include email addresses and phone numbers. Keep these private. The Ultimate plan includes customers, stock, orders and promotions by default. Shop overrides and key permissions still apply.
- Recipes require RevolutionKitchenBook. Stock requires RevolutionInventory. A null `available_units` means no known limit.
- Promotions require RevolutionPromotions. Check effective dates and qualifying items. Percentage values are in basis points and monetary values are in pence.

### Submit an Event

Use a key with **Submit to Inbox**. Leave **Workflow Event Types** blank to record events only. To advance a paid order, allow the exact event type on the key, configure **Add Incoming Webhook** in the published workflow and send a positive integer `data.order_id`. Check **Webhook Inbox** for the outcome. A receipt only confirms storage.

`api.submit_event("stock-01", "stock.checked", {"sku": "BREAD", "count": 12})` records an example stock count in the inbox. Use a unique ID per shop and keep it unchanged on retry. A duplicate ID does not run an action again. IDs and types allow 1–80 ASCII letters, digits, dots, underscores, colons or dashes. Send a JSON-compatible dictionary or list, keeping the complete request within 16,384 bytes. Limit `data` to 22 nested containers, counting the outer object or array. Exclude secrets and personal data.

### Handle Errors

Requests go directly to `https://api.revolutionpos.co.uk/v1/` with a ten-second default socket timeout. The client never follows redirects or retries automatically. Invalid arguments raise `ValueError`. `RevolutionError` exposes optional HTTP `status` and `retry_after` in seconds. Check the key for 401, shop access and scopes for 403, the record ID for 404 and input for 422. Respect the retry delay on 429 and use backoff on 503. An interrupted event request may have been accepted.

## Test Locally

Run `python -m unittest discover -s tests -v` from the repository root. The tests use mocked HTTPS responses and require no shop key.

[API Reference and Examples](https://api.revolutionpos.co.uk/docs) · [Postman Collection](https://api.revolutionpos.co.uk/docs?download=postman)
