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
