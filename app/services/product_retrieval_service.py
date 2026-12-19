import json
import os
import math
import re
from app.services.product_cache import ProductCache
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from app.services.open_food_facts_service import OpenFoodFactsService, ExternalAPITimeoutException
from app.services.sustainability_engine import SustainabilityEngine
from app.services.data_validator import ProductDataValidator

BARCODE_PATTERN = re.compile(r"^\d{8,14}$")


class ProductRetrievalService:
    _cached_products: Optional[Dict[str, Any]] = None
    _data_dir: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))

    @staticmethod
    def is_valid_barcode(barcode: str) -> bool:
        clean_barcode = str(barcode or "").strip()
        return bool(BARCODE_PATTERN.fullmatch(clean_barcode))

    @staticmethod
    def is_placeholder_barcode(barcode: str) -> bool:
        clean_barcode = str(barcode or "").strip()
        return bool(clean_barcode) and set(clean_barcode) == {"0"}

    @classmethod
    def _load_all_datasets(cls) -> Dict[str, Any]:
        if cls._cached_products is not None:
            return cls._cached_products

        merged_data = {}
        if os.path.exists(cls._data_dir):
            for filename in os.listdir(cls._data_dir):
                if filename.endswith(".json"):
                    file_path = os.path.join(cls._data_dir, filename)
                    try:
                        with open(file_path, "r", encoding="utf-8") as f:
                            content = json.load(f)
                            if isinstance(content, dict):
                                for k, v in content.items():
                                    merged_data[str(k).strip()] = v
                    except Exception as e:
                        print(f"[ERROR] Loading {filename}: {e}")

        cls._cached_products = merged_data
        print(f"[BACKEND] Loaded {len(cls._cached_products)} verified products in local cache.")
        return cls._cached_products

    @classmethod
    def get_product(cls, barcode: str) -> Optional[Dict[str, Any]]:
        clean_barcode = str(barcode or "").strip()
        if not cls.is_valid_barcode(clean_barcode) or cls.is_placeholder_barcode(clean_barcode):
            return None
        data = cls._load_all_datasets()

        # Known products take a local-only path. External enrichment is a separate job.
        local = data.get(clean_barcode)
        if local and local.get("barcode") and str(local.get("barcode")).strip() != clean_barcode:
            local = None
        cached, cached_at = ProductCache.get(clean_barcode)
        raw_product = dict(local or {})
        if cached and cached.get("barcode") == clean_barcode:
            # A newer exact-barcode registry snapshot can fill missing fields.
            # Keep score, grade and LCA payload from the same snapshot.
            for group in [("ecoscore_grade", "ecoscore_score", "ecoscore_data"), ("nutriscore_grade", "nutriscore_score")]:
                if any(cached.get(k) is not None and cached.get(k) != {} for k in group):
                    for k in group:
                        raw_product[k] = cached.get(k)
            for key, value in cached.items():
                if value is not None and value != "" and value != [] and value != {}:
                    raw_product[key] = value
        if not raw_product:
            raw_product = OpenFoodFactsService.fetch_by_barcode(clean_barcode)
            if raw_product:
                ProductCache.put(clean_barcode, raw_product)
                cached_at = datetime.now(timezone.utc).timestamp()
        source_name = (raw_product or {}).get("source", "Local product catalogue")

        if not raw_product:
            return None

        # Build standardized Product record without inventing missing values
        clean_name = str(raw_product.get("product_name") or "").strip()
        clean_variant = str(raw_product.get("variant") or raw_product.get("abbreviated_product_name") or raw_product.get("generic_name_en") or raw_product.get("generic_name") or "").strip()
        if clean_variant.lower() == clean_name.lower():
            clean_variant = ""
        clean_brand = str(raw_product.get("brand") or raw_product.get("brands") or "").strip()
        clean_category = str(raw_product.get("category") or raw_product.get("categories") or "").strip()
        clean_ingredients_text = str(raw_product.get("ingredients_text") or "").strip()
        raw_packaging = str(raw_product.get("packaging") or raw_product.get("packaging_text") or "").strip()
        clean_packaging = raw_packaging if SustainabilityEngine.is_valid_packaging(raw_packaging) else ""

        # Calculate authentic sustainability metrics via engine
        sustainability = SustainabilityEngine.evaluate(raw_product)

        carb_metric = sustainability.get("carbon_footprint", {})
        water_metric = sustainability.get("water_usage", {})
        pack_metric = sustainability.get("packaging_recyclability", {})

        # Extract structured nutrition facts & run category-aware plausibility validation
        category_bucket = ProductDataValidator.classify_category(raw_product)
        raw_nutriments = raw_product.get("nutriments") or {}
        nutriments_formatted = cls._format_nutriments(raw_nutriments)
        nutriments_clean, nutriment_warnings = ProductDataValidator.validate_nutriments(
            nutriments_formatted,
            raw_nutriments,
            raw_product,
            category_bucket=category_bucket,
        )

        # Extract structured ingredients hierarchy & validate percentages/additives
        raw_ingredients_list = raw_product.get("ingredients") or []
        ingredients_list, ingredient_warnings = ProductDataValidator.validate_ingredients(
            raw_ingredients_list,
            raw_product,
            category_bucket=category_bucket,
        )

        all_warnings = []
        for w in nutriment_warnings + ingredient_warnings:
            if w not in all_warnings:
                all_warnings.append(w)

        has_verification_flags = any(
            n.get("status") == "needs_verification" for n in nutriments_clean.values()
        ) or cls._has_ingredient_status(ingredients_list, "needs_verification")
        has_estimated_ingredients = cls._has_ingredient_status(ingredients_list, "estimated")
        if has_verification_flags or nutriment_warnings:
            data_quality_status = "needs_verification"
        elif has_estimated_ingredients:
            data_quality_status = "estimated_present"
        else:
            data_quality_status = "verified"

        allergens_text = str(raw_product.get("allergens") or "").strip()
        allergens_tags = raw_product.get("allergens_tags") or []
        additives_tags = raw_product.get("additives_tags") or []

        retrieved_at = datetime.now(timezone.utc).isoformat()
        registry_retrieved_at = raw_product.get("retrieved_at")
        source_url = str(raw_product.get("source_url") or "").strip()

        product_payload = {
            "barcode": clean_barcode,
            "product_name": clean_name if clean_name else "Not available",
            "variant": clean_variant,
            "brand": clean_brand if clean_brand else "Not available",
            "category": clean_category if clean_category else "Not available",
            "category_bucket": category_bucket,
            "quantity": str(raw_product.get("quantity") or "").strip(),
            "serving_size": str(raw_product.get("serving_size") or "").strip(),
            "image_url": str(raw_product.get("image_url") or "").strip(),
            "ingredients_text": clean_ingredients_text if clean_ingredients_text else "Not available",
            "ingredients": ingredients_list,
            "allergens": allergens_text if allergens_text else "Not declared",
            "allergens_tags": allergens_tags,
            "additives_tags": additives_tags,
            "palm_oil_free": sustainability.get("palm_oil_free"),
            "vegan": sustainability.get("vegan"),
            "vegetarian": sustainability.get("vegetarian"),
            "packaging": clean_packaging if clean_packaging else "Not available",
            
            # Environmental Score fields
            "eco_score_grade": sustainability.get("eco_score_grade"),
            "eco_score": sustainability.get("eco_score_numeric"),
            "eco_score_provenance": sustainability.get("eco_score_provenance"),
            "eco_score_provenance_label": sustainability.get("eco_score_provenance_label"),
            "eco_score_explanation": sustainability.get("eco_score_explanation"),
            
            # Carbon Footprint
            "carbon_footprint": carb_metric.get("value", "Not available"),
            "carbon_footprint_status": carb_metric.get("status", "unavailable"),
            "carbon_footprint_label": carb_metric.get("provenance_label", "Unavailable"),
            "carbon_footprint_explanation": carb_metric.get("methodology", "Carbon footprint unavailable.") + (" Source: " + carb_metric["source_url"] if carb_metric.get("source_url") else ""),
            
            # Water Impact
            "water_usage": water_metric.get("value", "Product-specific water impact unavailable"),
            "water_usage_status": water_metric.get("status", "unavailable"),
            "water_usage_label": water_metric.get("provenance_label", "Unavailable"),
            "water_usage_explanation": water_metric.get("methodology", "Water impact unavailable.") + (" Source: " + water_metric["source_url"] if water_metric.get("source_url") else ""),
            
            # Packaging Recyclability
            "packaging_recyclability": pack_metric.get("value", "Not available"),
            "packaging_status": pack_metric.get("status", "unavailable"),
            "packaging_label": pack_metric.get("provenance_label", "Unavailable"),
            "packaging_explanation": pack_metric.get("methodology", "Packaging composition not declared."),
            
            # Nutrition profile
            "nutriscore_grade": sustainability.get("nutriscore_grade") or "Not available",
            "nutriscore_status": sustainability.get("nutriscore_status", "unavailable"),
            "nutriscore_score": sustainability.get("nutriscore_score"),
            "nova_group": sustainability.get("nova_group"),
            "nutriments": nutriments_clean,
            
            # Data Quality & Traceability
            "data_quality_status": data_quality_status,
            "data_quality_warnings": all_warnings,
            
            # Metadata & Provenance
            "source": source_name,
            "source_url": source_url,
            "countries": raw_product.get("countries", []),
            "retrieved_at": retrieved_at,
            "registry_retrieved_at": registry_retrieved_at,
            "registry_cached_at": datetime.fromtimestamp(cached_at, timezone.utc).isoformat() if cached_at else None,
        }

        # Sections for clean structured contract
        environment_section = {
            "grade": sustainability.get("eco_score_grade"),
            "score": sustainability.get("eco_score_numeric"),
            "provenance": sustainability.get("eco_score_provenance"),
            "provenance_label": sustainability.get("eco_score_provenance_label"),
            "explanation": sustainability.get("eco_score_explanation"),
            "carbon": carb_metric,
            "water": water_metric,
            "packaging": pack_metric,
        }

        nutrition_section = {
            "nutriscore_grade": sustainability.get("nutriscore_grade"),
            "nutriscore_status": sustainability.get("nutriscore_status", "unavailable"),
            "nutriscore_score": sustainability.get("nutriscore_score"),
            "nova_group": sustainability.get("nova_group"),
            "nutriments": nutriments_clean,
            "validation_warnings": nutriment_warnings,
        }

        ingredients_section = {
            "text": clean_ingredients_text if clean_ingredients_text else "Not available",
            "items": ingredients_list,
            "allergens": allergens_text,
            "allergens_tags": allergens_tags,
            "additives_tags": additives_tags,
            "palm_oil_free": sustainability.get("palm_oil_free"),
            "vegan": sustainability.get("vegan"),
            "vegetarian": sustainability.get("vegetarian"),
            "validation_warnings": ingredient_warnings,
        }

        packaging_section = {
            "declared": clean_packaging if clean_packaging else "Not available",
            "recyclability": pack_metric.get("value"),
            "recyclability_status": pack_metric.get("status"),
            "recyclability_label": pack_metric.get("provenance_label"),
        }

        provenance_section = {
            "product_identity": "DIRECT PRODUCT DATA",
            "eco_score": sustainability.get("eco_score_provenance_label"),
            "carbon": carb_metric.get("provenance_label"),
            "water": water_metric.get("provenance_label"),
            "packaging": pack_metric.get("provenance_label"),
            "data_quality_status": data_quality_status,
            "data_quality_warnings": all_warnings,
            "source": source_name,
            "source_url": source_url,
            "retrieved_at": retrieved_at,
        }

        return {
            "source": source_name,
            "barcode": clean_barcode,
            "product": product_payload,
            "environment": environment_section,
            "nutrition": nutrition_section,
            "ingredients": ingredients_section,
            "packaging": packaging_section,
            "provenance": provenance_section,
            "raw_sustainability": sustainability
        }

    @classmethod
    def _has_ingredient_status(cls, items: List[Dict[str, Any]], target_status: str) -> bool:
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("validation_status") == target_status:
                return True
            if cls._has_ingredient_status(item.get("sub_ingredients") or [], target_status):
                return True
        return False

    @classmethod
    def _format_nutriments(cls, nutriments: Dict[str, Any]) -> Dict[str, Any]:
        """Extracts and formats key nutrients cleanly per 100g and per serving."""
        keys = [
            ("energy_kcal", ["energy-kcal_100g"], "kcal"),
            ("energy_kj", ["energy-kj_100g", "energy_100g"], "kJ"),
            ("fat", ["fat_100g"], "g"),
            ("saturated_fat", ["saturated-fat_100g"], "g"),
            ("carbohydrates", ["carbohydrates_100g"], "g"),
            ("sugars", ["sugars_100g"], "g"),
            ("fiber", ["fiber_100g"], "g"),
            ("proteins", ["proteins_100g"], "g"),
            ("salt", ["salt_100g"], "g"),
            ("sodium", ["sodium_100g"], "g"),
        ]

        formatted = {}
        for out_key, candidates, unit in keys:
            val = None
            for cand in candidates:
                if cand in nutriments and nutriments[cand] is not None:
                    try:
                        candidate = float(nutriments[cand])
                        if math.isfinite(candidate) and candidate >= 0:
                            val = round(candidate, 3)
                            break
                    except (ValueError, TypeError):
                        pass
            
            serving_cand = out_key.replace("_", "-") + "_serving"
            serving_val = None
            if serving_cand in nutriments and nutriments[serving_cand] is not None:
                try:
                    candidate = float(nutriments[serving_cand])
                    if math.isfinite(candidate) and candidate >= 0:
                        serving_val = round(candidate, 3)
                except (ValueError, TypeError):
                    pass

            formatted[out_key] = {
                "per_100g": val,
                "per_serving": serving_val,
                "unit": unit
            }
        return formatted

    @classmethod
    def refresh_product(cls, barcode: str):
        """Explicit enrichment path for scheduled or operator-initiated jobs."""
        product = OpenFoodFactsService.fetch_by_barcode(barcode)
        if product is not None and product.get("barcode") == barcode:
            ProductCache.put(barcode, product)
            return True
        return False

    @classmethod
    def get_featured_products(cls, limit: int = 10) -> List[Dict[str, Any]]:
        """Returns sample verified products for initial display in the app."""
        data = cls._load_all_datasets()
        results = []
        for barcode in list(data.keys())[:limit]:
            prod_record = cls.get_product(barcode)
            if prod_record:
                results.append(prod_record["product"])
        return results