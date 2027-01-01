import json
import unittest
from unittest.mock import Mock, patch

from revolution_api import Client, RevolutionError

KEY = "fixture-only"


class ClientTests(unittest.TestCase):
    def setUp(self):
        transport = patch("revolution_api.client.HTTPSConnection")
        self.factory = transport.start()
        self.addCleanup(transport.stop)
        self.connection = self.factory.return_value
        self.client = Client(KEY, timeout=3)

    def respond(self, data, status=200, retry=None):
        response = Mock(status=status)
        response.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
        response.getheader.return_value = retry
        self.connection.getresponse.return_value = response
        return response

    def test_api_operations(self):
        self.respond({"data": [], "total": 0})
        result = self.client.call_api("GET", "categories", {"fields": "id,name", "page": 2})
        self.assertEqual(result["total"], 0)
        self.assertEqual(self.connection.request.call_args.args[1], "/v1/categories?fields=id%2Cname&page=2")
        self.respond({"data": {"id": 4}}, 201)
        for method, resource in [("POST", "sandbox/customers"), ("PATCH", "sandbox/customers/4")]:
            self.client.call_api(method, resource, {}, {"name": "Test"}, "customer-041")
            verb, path, body, headers = self.connection.request.call_args.args
            self.assertEqual((verb, path, json.loads(body)), (method, "/v1/" + resource, {"name": "Test"}))
            self.assertEqual(headers["Idempotency-Key"], "customer-041")
        for args in [("GET", "../customers"), ("GET", "https://example.com"),
                     ("POST", "customers", {}, {}), ("PATCH", "products/2", {}, {}, "x\nheader: bad")]:
            with self.assertRaises(ValueError):
                self.client.call_api(*args)
        self.assertEqual(self.connection.request.call_count, 3)

    def test_public_status(self):
        self.respond({"service": "RevolutionAPI", "version": 1})
        for api in [self.client, Client()]:
            self.assertEqual(api.get_status()["version"], 1)
            self.connection.request.assert_called_with(
                "GET", "/v1/status", None, {"Accept": "application/json"}
            )
        self.assertNotIn(KEY, repr(self.client))

    def test_lists(self):
        for name, page in [("products", 1), ("sales", 2), ("transactions", 3), ("recipes", 100000),
                           ("customers", 2), ("stock", 2), ("orders", 2), ("promotions", 2)]:
            result = {"page": page, "more": True, "data": []}
            if name in ("products", "stock"):
                result["version"] = None
            self.respond(result)
            method = getattr(self.client, "list_stock_levels" if name == "stock" else "list_" + name)
            self.assertEqual(method() if page == 1 else method(page), result)
            self.factory.assert_called_with("api.revolutionpos.co.uk", timeout=3)
            self.connection.request.assert_called_with(
                "GET", f"/v1/{name}?page={page}", None,
                {"Accept": "application/json", "Authorization": "Bearer " + KEY}
            )
        self.assertEqual(self.connection.close.call_count, 8)

    def test_filtered_lists_and_individual_reads(self):
        reads = [
            ("products", "product", {
                "q": "Tea & café #1", "sku": "B/1?=+", "classification_id": 12, "min_price_pence": 0,
            }, "q=Tea%20%26%20caf%C3%A9%20%231&sku=B%2F1%3F%3D%2B&classification_id=12&min_price_pence=0"),
            ("sales", "sale", {"sku": "BREAD"}, "sku=BREAD"),
            ("transactions", "transaction", {"method": "cash"}, "method=cash"),
            ("recipes", "recipe", {"q": "Bread"}, "q=Bread"),
            ("customers", "customer", {"q": "Morgan"}, "q=Morgan"),
            ("stock", "stock_level", {"out_of_stock": False}, "out_of_stock=0"),
            ("orders", "order", {"state": "paid"}, "state=paid"),
            ("promotions", "promotion", {"active": True}, "active=1"),
        ]
        for resource, name, filters, encoded in reads:
            record = {"product_id" if resource == "stock" else "id": 42}
            if resource == "products":
                record.update(selling_options=[{"code": "each", "units": 1}],
                              modifiers=[{"choice": {"max": 2}}], contains_codes=None)
            single = {"data": record}
            if resource in ("products", "stock"):
                single["version"] = 3
            page = {**single, "data": [record], "page": 3, "more": False}
            self.respond(page)
            self.assertEqual(getattr(self.client, "list_" + name + "s")(3, filters), page)
            self.assertEqual(self.connection.request.call_args.args[1], f"/v1/{resource}?page=3&{encoded}")
            self.respond(single)
            self.assertEqual(getattr(self.client, "get_" + name)(42), single)
            self.connection.request.assert_called_with(
                "GET", f"/v1/{resource}/42", None,
                {"Accept": "application/json", "Authorization": "Bearer " + KEY},
            )

    def test_bad_ids_filters_and_malformed_record(self):
        for bad_id in [0, -1, "42", "1/stock", True, 2.5]:
            self.assertRaises(ValueError, self.client.get_product, bad_id)
        for filters in [{"page": 2}, {"page[]": 1}, {"q": []}, {"q": None}, {"q&page": 4}, []]:
            self.assertRaises(ValueError, self.client.list_orders, 1, filters)
        self.assertRaises(ValueError, Client().get_promotion, 1)
        self.factory.assert_not_called()
        self.respond({"data": []})
        self.assertRaises(RevolutionError, self.client.get_order, 1)
        self.respond({"error": "not_found"}, 404)
        with self.assertRaises(RevolutionError) as caught:
            self.client.get_stock_level(1)
        self.assertEqual(caught.exception.status, 404)

    def test_event_and_duplicate(self):
        data = {"sku": "BREAD", "count": 12}
        for status, receipt in [(202, "received"), (200, "duplicate")]:
            self.respond({"status": receipt}, status)
            result = self.client.submit_event("stock-01", "stock.checked", data)
            self.assertEqual(result["status"], receipt)
            method, path, body, headers = self.connection.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/webhooks"))
            self.assertEqual(headers["Authorization"], "Bearer " + KEY)
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(json.loads(body), {"id": "stock-01", "type": "stock.checked", "data": data})
        self.assertEqual(self.connection.request.call_count, 2)

    def test_input_validation(self):
        for page in [0, 100001, 1.2, "1", True]:
            self.assertRaises(ValueError, self.client.list_products, page)
        self.assertRaises(ValueError, Client().list_recipes)
        self.assertRaises(ValueError, Client, KEY + "\n")
        self.assertRaises(ValueError, Client, KEY, timeout=0)
        for data in [None, False, "bad", [float("nan")], {"value": "£" * 8200}]:
            self.assertRaises(ValueError, self.client.submit_event, "id", "type", data)
        self.assertRaises(ValueError, self.client.submit_event, "bad id", "type", {})
        self.assertRaises(ValueError, self.client.submit_event, "id", "a" * 81, [])
        self.factory.assert_not_called()

    def test_size_and_depth_boundaries(self):
        self.respond({"status": "received"}, 202)
        overhead = len(b'{"id":"i","type":"t","data":[""]}')
        exact = "x" * (16384 - overhead)
        self.client.submit_event("i", "t", [exact])
        self.assertRaises(ValueError, self.client.submit_event, "i", "t", [exact + "£"])
        nested = []
        for _ in range(21):
            nested = [nested]
        self.client.submit_event("j", "t", nested)
        self.assertRaises(ValueError, self.client.submit_event, "j", "t", [nested])
        self.assertEqual(self.connection.request.call_count, 2)

    def test_redirect_and_rate_limit(self):
        for code, retry, expected in [(302, None, None), (429, "60", 60), (503, "bad", None)]:
            response = self.respond({"error": KEY}, code, retry)
            with self.assertRaises(RevolutionError) as caught:
                self.client.list_sales()
            self.assertEqual(caught.exception.status, code)
            self.assertEqual(caught.exception.retry_after, expected)
            self.assertNotIn(KEY, str(caught.exception))
            response.read.assert_not_called()
        self.assertEqual(self.connection.request.call_count, 3)

    def test_unknown_response_and_timeout(self):
        for payload in [b"not-json", [], {"page": 9, "more": False, "data": []}]:
            self.respond(payload)
            self.assertRaises(RevolutionError, self.client.list_sales)
        self.connection.request.side_effect = TimeoutError(KEY)
        with self.assertRaises(RevolutionError) as caught:
            self.client.get_status()
        self.assertIsNone(caught.exception.status)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual(self.connection.close.call_count, 4)


if __name__ == "__main__":
    unittest.main()
