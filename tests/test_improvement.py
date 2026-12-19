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
from app.services.data_validator import ProductDataValidator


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

    def test_maggi_and_parleg_variants_remain_distinct(self):
        maggi_70 = self.client.get("/product/8901058851298").json()["product"]
        maggi_alt_70 = self.client.get("/product/8901058022193").json()["product"]
        maggi_280 = self.client.get("/product/8901058000269").json()["product"]
        maggi_75 = self.client.get("/product/8901058017687").json()["product"]
        maggi_magic = self.client.get("/product/89080153").json()["product"]

        self.assertEqual(maggi_70["eco_score"], 63)
        self.assertEqual(maggi_alt_70["eco_score"], 65)
        self.assertEqual(maggi_280["quantity"], "280g")
        self.assertIsNone(maggi_280["eco_score"])
        self.assertEqual(maggi_75["eco_score"], 58)
        self.assertEqual(maggi_magic["quantity"], "6g")
        self.assertEqual(maggi_magic["nutriscore_status"], "not_applicable")

        parle_32 = self.client.get("/product/8901719112683").json()["product"]
        parle_45 = self.client.get("/product/8901719134845").json()["product"]
        parle_800 = self.client.get("/product/8901719131219").json()["product"]
        self.assertEqual(parle_32["quantity"], "32 g")
        self.assertIsNone(parle_32["eco_score"])
        self.assertEqual(parle_45["eco_score"], 37)
        self.assertEqual(parle_800["eco_score"], 47)
        self.assertEqual(parle_800["quantity"], "800g")
        self.fetch.assert_not_called()

    def test_external_record_rejects_mismatched_barcode(self):
        self.mock.stop()
        try:
            request = httpx.Request("GET", "https://world.openfoodfacts.org")
            mismatched_payload = {
                "status": 1,
                "code": "9999999999999",
                "product": {"code": "9999999999999", "product_name": "Wrong Brand Substitute"},
            }
            with patch(
                "app.services.open_food_facts_service.httpx.get",
                return_value=httpx.Response(200, json=mismatched_payload, request=request),
            ):
                with self.assertRaises(ExternalAPITimeoutException):
                    OpenFoodFactsService.fetch_by_barcode("8901058999999")
        finally:
            self.mock.start()

    def test_not_applicable_grade_f_and_wfn_water_metrics(self):
        kinley = self.client.get("/product/8901764082405").json()
        self.assertEqual(kinley["environment"]["provenance"], "not_applicable")
        self.assertEqual(kinley["product"]["eco_score_provenance_label"], "Not applicable")

        salt = self.client.get("/product/8904043901015").json()
        self.assertEqual(salt["nutrition"]["nutriscore_status"], "not_applicable")
        self.assertEqual(salt["product"]["nutriscore_grade"], "Not applicable")

        oats = self.client.get("/product/8901088213608").json()
        self.assertEqual(oats["environment"]["water"]["numeric_value"], 2416)
        self.assertEqual(oats["environment"]["water"]["status"], "category_baseline")

        milk = self.client.get("/product/8901262260121").json()
        self.assertEqual(milk["environment"]["water"]["numeric_value"], 1020)

        peanut = self.client.get("/product/8908010900070").json()
        self.assertEqual(peanut["environment"]["water"]["numeric_value"], 3974)

        grade_f = SustainabilityEngine.evaluate({"ecoscore_grade": "f", "ecoscore_score": 12})
        self.assertEqual(grade_f["eco_score_grade"], "f")
        self.assertEqual(grade_f["eco_score_numeric"], 12)

    def test_tata_salt_flags_implausible_salt_sodium_and_estimates(self):
        resp = self.client.get("/product/8904043901015")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        p = body["product"]

        self.assertEqual(p["category_bucket"], "table_salt")
        self.assertEqual(p["data_quality_status"], "needs_verification")
        self.assertGreaterEqual(len(p["data_quality_warnings"]), 3)

        # Implausible 0 g salt/sodium withheld while raw source values are preserved
        self.assertEqual(p["nutriments"]["salt"]["status"], "needs_verification")
        self.assertIsNone(p["nutriments"]["salt"]["per_100g"])
        self.assertEqual(p["nutriments"]["salt"]["raw_per_100g"], 0.0)
        self.assertEqual(p["nutriments"]["sodium"]["status"], "needs_verification")
        self.assertIsNone(p["nutriments"]["sodium"]["per_100g"])

        # Legitimate zeros (0 kcal, 0 fat, 0 carbs) remain valid on pure salt
        self.assertEqual(p["nutriments"]["energy_kcal"]["status"], "valid")
        self.assertEqual(p["nutriments"]["energy_kcal"]["per_100g"], 0.0)

        # Nutri-Score remains legitimately Not applicable
        self.assertEqual(p["nutriscore_status"], "not_applicable")
        self.assertEqual(p["nutriscore_grade"], "Not applicable")

        # Implausible OFF percent_estimate (68.4%, 21.1%, 10.6%) must not be shown
        for ing in p["ingredients"]:
            self.assertEqual(ing["validation_status"], "needs_verification")
            self.assertIsNone(ing["percent"])
            self.assertIsNone(ing["declared_percent"])
            self.assertIsNone(ing["estimated_percent"])

    def test_maggi_outlier_salt_and_percent_basis_separation(self):
        # 8901058022193 has salt_100g=2500 / sodium_100g=1000 in OFF
        maggi_outlier = self.client.get("/product/8901058022193").json()["product"]
        self.assertEqual(maggi_outlier["data_quality_status"], "needs_verification")
        self.assertEqual(maggi_outlier["nutriments"]["salt"]["status"], "needs_verification")
        self.assertIsNone(maggi_outlier["nutriments"]["salt"]["per_100g"])
        self.assertEqual(maggi_outlier["nutriments"]["salt"]["raw_per_100g"], 2500.0)

        # 8901058851298 must never promote percent_estimate into declared percent
        maggi_70 = self.client.get("/product/8901058851298").json()["product"]
        first_ing = maggi_70["ingredients"][0]
        self.assertIsNone(first_ing["percent"])
        self.assertIsNone(first_ing["declared_percent"])
        self.assertEqual(first_ing["percent_basis"], "registry_estimate")

        # OpenFoodFactsService._clean_ingredients_list strictly separates declared vs estimated
        cleaned = OpenFoodFactsService._clean_ingredients_list([
            {"text": "Wheat Flour", "percent": 68, "percent_estimate": 67.5},
            {"text": "Sugar", "percent_estimate": 16.26},
        ])
        self.assertEqual(cleaned[0]["declared_percent"], 68.0)
        self.assertEqual(cleaned[0]["percent"], 68.0)
        self.assertEqual(cleaned[0]["percent_basis"], "declared")
        self.assertIsNone(cleaned[1]["declared_percent"])
        self.assertIsNone(cleaned[1]["percent"])
        self.assertEqual(cleaned[1]["estimated_percent"], 16.26)
        self.assertEqual(cleaned[1]["percent_basis"], "registry_estimate")

    def test_category_plausibility_across_condiments_cereals_water_and_biscuits(self):
        # Kissan ketchup: saturated_fat (1.0) > fat (0.1) is flagged
        kissan = self.client.get("/product/8901030699085").json()["product"]
        self.assertEqual(kissan["nutriments"]["saturated_fat"]["status"], "needs_verification")
        self.assertIsNone(kissan["nutriments"]["saturated_fat"]["per_100g"])

        # Saffola Oats: >100% estimate (111.23%) is withheld
        oats = self.client.get("/product/8901088213608").json()["product"]
        self.assertIsNone(oats["ingredients"][0]["estimated_percent"])
        self.assertEqual(oats["ingredients"][0]["validation_status"], "needs_verification")

        # Kinley Water: 16.7% mineral estimates withheld, 0 kcal stays valid
        kinley = self.client.get("/product/8901764082405").json()["product"]
        self.assertEqual(kinley["nutriments"]["energy_kcal"]["status"], "valid")
        self.assertEqual(kinley["nutriments"]["energy_kcal"]["per_100g"], 0.0)
        sodium_ing = [i for i in kinley["ingredients"] if "Sodium" in i["text"]][0]
        self.assertEqual(sodium_ing["validation_status"], "needs_verification")
        self.assertIsNone(sodium_ing["estimated_percent"])

        # Generalized validator flags all-zero biscuit nutrition & salt-in-ingredients with 0g salt
        zero_biscuit = ProductRetrievalService._format_nutriments({
            "energy-kcal_100g": 0, "fat_100g": 0, "carbohydrates_100g": 0, "proteins_100g": 0, "salt_100g": 0
        })
        val_biscuit, warn_biscuit = ProductDataValidator.validate_nutriments(
            zero_biscuit, {}, {"category": "Biscuits", "ingredients_text": "Wheat flour, sugar, salt"}
        )
        self.assertEqual(val_biscuit["energy_kcal"]["status"], "needs_verification")
        self.assertEqual(val_biscuit["salt"]["status"], "needs_verification")
        self.assertTrue(len(warn_biscuit) >= 1)


if __name__ == "__main__":
    unittest.main()
