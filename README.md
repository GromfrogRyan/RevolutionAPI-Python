# RevolutionAPI for Python

Read shop data and submit events from Python 3.10 or later using the standard library.

[RevolutionAPI Documentation](https://api.revolutionpos.co.uk/docs) · [OpenAPI Contract](https://api.revolutionpos.co.uk/openapi.json) · [Source](https://github.com/GromfrogRyan/RevolutionAPI-Python)

## Get Started

Install the release from GitHub in your virtual environment. Git must have access to the repository.

```sh
python -m pip install 'git+https://github.com/GromfrogRyan/RevolutionAPI-Python.git@v1.1.0'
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

## Operations

| Method | Shop Scope | Result |
| --- | --- | --- |
| `get_status()` | Public | Service and API version |
| `list_products(page)` | `products` | Published offers, base prices and catalogue version |
| `list_sales(page)` | `sales` | Paid sale lines before refund adjustments |
| `list_transactions(page)` | `transactions` | Original paid orders including separate tips |
| `list_recipes(page)` | `recipes` | Recipes and ingredient quantities |
| `submit_event(event_id, event_type, data)` | `incoming` | `received` or `duplicate` |

Each list returns a dictionary with `data`, `page` and `more`. Start at page 1 (the default) and increment while `more` is true, up to page 100000. Each page contains up to 50 records. Restart a product import if `version` changes during paging. Prices are in integer pence.

### Submit an Event

Use a key with **Submit to Inbox**. Leave **Workflow Event Types** blank to record events only. To advance a paid order, allow the exact event type on the key, configure **Add Incoming Webhook** in the published workflow and send a positive integer `data.order_id`. Check **Webhook Inbox** for the outcome. A receipt only confirms storage.

`api.submit_event("stock-01", "stock.checked", {"sku": "BREAD", "count": 12})` records an example stock count in the inbox. Use a unique ID per shop and keep it unchanged on retry. A duplicate ID does not run an action again. IDs and types allow 1–80 ASCII letters, digits, dots, underscores, colons or dashes. Send a JSON-compatible dictionary or list, keeping the complete request within 16,384 bytes. Limit `data` to 22 nested containers, counting the outer object or array. Exclude secrets and personal data.

### Handle Errors

Requests go directly to `https://api.revolutionpos.co.uk/v1/` with a ten-second default socket timeout. The client never follows redirects or retries automatically. Invalid arguments raise `ValueError`. `RevolutionError` exposes optional HTTP `status` and `retry_after` in seconds. Check the key for 401, shop access and scopes for 403, and input for 422. Respect the retry delay on 429 and use backoff on 503. An interrupted event request may have been accepted.

## Test Locally

Run `python -m unittest discover -s tests -v` from the repository root. The tests use mocked HTTPS responses and require no shop key.

## New Reads in v1.1.0

| Method | Endpoint | Permission |
| --- | --- | --- |
| `list_customers(page)` | `GET /v1/customers` | `customers` |
| `list_stock_levels(page)` | `GET /v1/stock` | `stock` |
| `list_orders(page)` | `GET /v1/orders` | `orders` |
| `list_promotions(page)` | `GET /v1/promotions` | `promotions` |

Ultimate includes these reads by default. Shop overrides still apply. Create a new scoped key for the permissions you need. Customers includes email and phone. Keep these values private. Orders return item summaries and an optional customer ID.

Stock requires RevolutionInventory. Null available units means no known cap. Check the sold-out flag for the smallest pack and restart paging if the catalogue version changes. Promotions require RevolutionPromotions. Check the effective dates and qualifying items. Percentage values are in basis points and monetary values are in pence.

[API reference and examples](https://api.revolutionpos.co.uk/docs) · [Postman collection](https://api.revolutionpos.co.uk/docs?download=postman)
