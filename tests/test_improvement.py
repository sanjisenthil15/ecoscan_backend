"""Offline regression tests. Registry requests are mocked, never live."""
import os
import tempfile
import unittest
import httpx
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.services.sustainability_engine import SustainabilityEngine
from app.services.open_food_facts_service import OpenFoodFactsService, ExternalAPITimeoutException
from app.services.product_retrieval_service import ProductRetrievalService
from app.services.product_cache import ProductCache


class TestImprovement(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"ECOSCAN_CACHE_PATH": self.tmp.name + "/products.db"})
        self.env.start()
        self.mock = patch.object(OpenFoodFactsService, "fetch_by_barcode", side_effect=AssertionError("Unmocked registry request"))
        self.fetch = self.mock.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.mock.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_health_and_featured_avoids_external(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        r = self.client.get("/products/featured?limit=6")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["products"]), 6)
        self.fetch.assert_not_called()

    def test_valid_known_maggi_is_local(self):
        r = self.client.get("/product/8901058851298")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["environment"]["score"], 63)
        self.assertEqual(data["environment"]["carbon"]["numeric_value"], 1.68)
        self.assertEqual(data["environment"]["carbon"]["status"], "category_baseline")
        self.assertEqual(data["environment"]["water"]["status"], "unavailable")
        self.assertEqual(data["product"]["water_usage_status"], "unavailable")
        self.fetch.assert_not_called()

    def test_sourced_wheat_reference(self):
        data = self.client.get("/product/8901725121181").json()
        water = data["environment"]["water"]
        self.assertEqual(water["numeric_value"], 1849)
        self.assertEqual(water["status"], "category_baseline")
        self.assertEqual(sum(water["components"].values()), 1849)
        self.assertIn("waterfootprint.org", water["source_url"])
        self.assertEqual(data["nutrition"]["nutriscore_grade"], "A")

    def test_missing_and_malformed_metrics(self):
        val = SustainabilityEngine.evaluate({"ecoscore_score": 0, "nutriscore_score": 0,
            "ecoscore_data": {"agribalyse": {"co2_total": "invalid"}}, "water_usage": "999",
            "ingredients_text": "Sugar"})
        self.assertEqual(val["eco_score_numeric"], 0)
        self.assertIsNone(val["eco_score_grade"])
        self.assertEqual(val["nutriscore_score"], 0)
        self.assertEqual(val["carbon_footprint"]["status"], "unavailable")
        self.assertEqual(val["water_usage"]["status"], "unavailable")
        self.assertIsNone(val["palm_oil_free"])

    def test_normalization_preserves_zero(self):
        v = OpenFoodFactsService._normalize_product({"product_name": "Test",
            "environmental_score_score": 0, "nutriscore_score": 0}, "12345678", "Test")
        self.assertEqual(v["ecoscore_score"], 0)
        self.assertEqual(v["nutriscore_score"], 0)

    def test_kj_not_kcal_and_no_serving_confusion(self):
        v = ProductRetrievalService._format_nutriments({"energy_100g": 420, "fat": 4, "salt_100g": 0})
        self.assertEqual(v["energy_kj"]["per_100g"], 420)
        self.assertIsNone(v["energy_kcal"]["per_100g"])
        self.assertIsNone(v["fat"]["per_100g"])
        self.assertEqual(v["salt"]["per_100g"], 0)

    def test_different_sku_no_borrowing(self):
        data = self.client.get("/product/8901719112683").json()
        self.assertEqual(data["barcode"], "8901719112683")
        self.assertEqual(data["environment"]["carbon"]["status"], "unavailable")
        self.fetch.assert_not_called()

    def test_unknown_and_outage_distinguished(self):
        self.fetch.side_effect = None
        self.fetch.return_value = None
        self.assertEqual(self.client.get("/product/1234567890123").status_code, 404)
        self.fetch.side_effect = ExternalAPITimeoutException("upstream down")
        self.assertEqual(self.client.get("/product/1234567890123").status_code, 504)

    def test_exact_barcode_lookup_persists(self):
        self.fetch.side_effect = None
        self.fetch.return_value = {"barcode": "1234567890123", "product_name": "Fixture", "source": "Mock registry"}
        self.assertEqual(self.client.get("/product/1234567890123").status_code, 200)
        self.assertEqual(ProductCache.get("1234567890123")[0]["product_name"], "Fixture")
        self.fetch.reset_mock()
        self.assertEqual(self.client.get("/product/1234567890123").status_code, 200)
        self.fetch.assert_not_called()

    def test_provider_outage_is_not_not_found(self):
        self.mock.stop()
        try:
            request = httpx.Request("GET", "https://world.openfoodfacts.org")
            with patch("app.services.open_food_facts_service.httpx.get",
                       return_value=httpx.Response(429, request=request)):
                with self.assertRaises(ExternalAPITimeoutException):
                    OpenFoodFactsService.fetch_by_barcode("1234567890123")
        finally:
            self.mock.start()

    def test_optional_ai_has_deterministic_fallback(self):
        with patch("app.services.gemini_service._get_genai_client", return_value=None):
            result = self.client.get("/product/8901058851298/insights")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["insights"]["provenance"], "deterministic_verified")

    def test_refresh_known_record(self):
        barcode = "8901719134845"
        self.fetch.side_effect = None
        self.fetch.return_value = {"barcode": barcode, "product_name": "Parle-G Fixture",
            "ecoscore_grade": "c", "ecoscore_score": 50, "source": "Mock registry"}
        self.assertTrue(ProductRetrievalService.refresh_product(barcode))
        data = self.client.get("/product/" + barcode).json()
        self.assertEqual(data["environment"]["score"], 50)
        self.assertEqual(data["environment"]["grade"], "c")
        self.assertEqual(data["environment"]["carbon"]["status"], "unavailable")

    def test_invalid_barcodes_rejected_without_external_calls(self):
        for bad_code in ["abc", "1234567", "123456789012345", "1234-5678"]:
            resp = self.client.get(f"/product/{bad_code}")
            self.assertEqual(resp.status_code, 400, f"Expected 400 for {bad_code}")
            body = resp.json()
            self.assertFalse(body["success"])
            self.assertEqual(body["status"], "invalid_barcode")
            insights_resp = self.client.get(f"/product/{bad_code}/insights")
            self.assertEqual(insights_resp.status_code, 400)
        self.fetch.assert_not_called()

    def test_placeholder_zero_barcode_returns_404(self):
        resp = self.client.get("/product/0000000000000")
        self.assertEqual(resp.status_code, 404)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["status"], "not_found")
        self.fetch.assert_not_called()

    def test_sqlite_cache_persistence_corrupt_recovery_and_health_details(self):
        ProductCache.put("8900000000001", {"barcode": "8900000000001", "product_name": "Cached Item", "source": "Cache"})
        self.assertEqual(ProductCache.count(), 1)
        payload, updated = ProductCache.get("8900000000001")
        self.assertEqual(payload["product_name"], "Cached Item")
        self.assertIsNotNone(updated)

        # Simulate corrupt JSON row in SQLite; get() must recover safely instead of crashing
        with ProductCache.connect() as db:
            db.execute("INSERT OR REPLACE INTO products VALUES (?, ?, ?)", ("8900000000002", "{bad-json", 1.0))
        corrupt_payload, corrupt_ts = ProductCache.get("8900000000002")
        self.assertIsNone(corrupt_payload)
        self.assertIsNone(corrupt_ts)

        details = self.client.get("/health/details")
        self.assertEqual(details.status_code, 200)
        body = details.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["cache_status"], "ok")
        self.assertGreaterEqual(body["dataset_products"], 261)
        self.assertEqual(body["cached_external_products"], 2)


if __name__ == "__main__":
    unittest.main()
