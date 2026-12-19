import httpx
import os
from datetime import datetime, timezone
from dotenv import load_dotenv
load_dotenv()
from typing import Optional, Dict, Any, List

class ExternalAPITimeoutException(Exception):
    """Raised when external food/beauty registry requests time out."""
    pass

class OpenFoodFactsService:
    """
    Service to fetch live, authentic product records from Open Food Facts (API v3 & v2) & Open Beauty Facts.
    """
    OFF_V3_URL = "https://world.openfoodfacts.org/api/v3/product/{barcode}.json"
    OFF_V2_URL = "https://world.openfoodfacts.org/api/v2/product/{barcode}.json"
    OBF_V3_URL = "https://world.openbeautyfacts.org/api/v3/product/{barcode}.json"
    OBF_V2_URL = "https://world.openbeautyfacts.org/api/v2/product/{barcode}.json"
    USER_AGENT = os.getenv("ECOSCAN_USER_AGENT", "EcoScanAR-App/1.1 (student project; configure contact before live refresh)")

    REQUESTED_FIELDS = [
        "code",
        "product_name",
        "product_name_en",
        "abbreviated_product_name",
        "generic_name",
        "generic_name_en",
        "brands",
        "brand_owner",
        "categories",
        "categories_tags",
        "image_url",
        "image_front_url",
        "image_front_small_url",
        "ingredients_text",
        "ingredients_text_en",
        "ingredients",
        "packaging",
        "packaging_text",
        "packagings",
        "ecoscore_grade",
        "ecoscore_score",
        "ecoscore_data",
        "environmental_score_grade",
        "environmental_score_score",
        "environmental_score_data",
        "nutriscore_grade",
        "nutriscore_score",
        "nutriscore_data",
        "nutrition_grade_fr",
        "nutrition_grades",
        "nova_group",
        "nutriments",
        "allergens",
        "allergens_tags",
        "additives_tags",
        "ingredients_analysis_tags",
        "quantity",
        "product_quantity",
        "product_quantity_unit",
        "serving_size",
        "countries_tags",
    ]
    REQUESTED_FIELDS_STR = ",".join(REQUESTED_FIELDS)

    @classmethod
    def fetch_by_barcode(cls, barcode: str) -> Optional[Dict[str, Any]]:
        clean_code = str(barcode).strip()
        headers = {"User-Agent": cls.USER_AGENT}
        params = {"fields": cls.REQUESTED_FIELDS_STR}
        # One request per registry, bounded timeout; no repeated version fallbacks.
        unavailable = False
        for url, source in ((cls.OFF_V2_URL, "Open Food Facts API"),
                            (cls.OBF_V2_URL, "Open Beauty Facts API")):
            try:
                response = httpx.get(url.format(barcode=clean_code), params=params,
                                     headers=headers, timeout=5.0, follow_redirects=True)
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                data = response.json()
                if data.get("status") == 0:
                    continue
                if data.get("status") != 1 or not isinstance(data.get("product"), dict):
                    unavailable = True
                    continue
                product = data["product"]
                returned_code = str(product.get("code") or data.get("code") or "").strip()
                if returned_code != clean_code:
                    # Do not mix different SKUs.
                    unavailable = True
                    continue
                result = cls._normalize_product(product, clean_code, source)
                if result.get("product_name"):
                    return result
                unavailable = True
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                unavailable = True
        if unavailable:
            raise ExternalAPITimeoutException("At least one registry could not be queried reliably.")
        return None

    @classmethod
    def _normalize_product(cls, p: Dict[str, Any], barcode: str, source_name: str) -> Dict[str, Any]:
        # Extract best available name
        name = (
            p.get("product_name_en")
            or p.get("product_name")
            or p.get("generic_name_en")
            or p.get("generic_name")
            or ""
        )
        
        # Extract brand
        brand = p.get("brands") or p.get("brand_owner") or ""
        
        # Extract category
        categories = p.get("categories") or p.get("categories_tags", [])
        if isinstance(categories, list) and categories:
            category = categories[0].replace("en:", "").replace("-", " ").title()
        elif isinstance(categories, str) and categories:
            category = categories.split(",")[0].strip()
        else:
            category = ""

        # Extract image
        image_url = (
            p.get("image_url")
            or p.get("image_front_url")
            or p.get("image_front_small_url")
            or ""
        )

        # Extract complete ingredients
        ingredients_text = (
            p.get("ingredients_text_en")
            or p.get("ingredients_text")
            or ""
        )
        raw_ingredients_list = p.get("ingredients") or []
        cleaned_ingredients = cls._clean_ingredients_list(raw_ingredients_list)

        # Extract packaging (direct text, or extract from packagings array)
        packaging = p.get("packaging") or p.get("packaging_text") or ""
        packagings_list = p.get("packagings") or []
        if not packaging and isinstance(packagings_list, list) and packagings_list:
            extracted_parts = []
            for item in packagings_list:
                if isinstance(item, dict):
                    shape = item.get("shape", {})
                    if isinstance(shape, dict) and shape.get("id"):
                        extracted_parts.append(shape["id"].replace("en:", "").replace("-", " ").title())
                    elif isinstance(shape, str) and shape:
                        extracted_parts.append(shape.replace("en:", "").replace("-", " ").title())

                    material = item.get("material", {})
                    if isinstance(material, dict) and material.get("id"):
                        extracted_parts.append(material["id"].replace("en:", "").replace("-", " ").title())
                    elif isinstance(material, str) and material:
                        extracted_parts.append(material.replace("en:", "").replace("-", " ").title())
            if extracted_parts:
                packaging = ", ".join(dict.fromkeys(extracted_parts))

        # Extract Environmental Score data (support API v3 environmental_score_* & legacy ecoscore_*)
        ecoscore_data = p.get("environmental_score_data") or p.get("ecoscore_data") or {}
        ecoscore_grade = (
            p.get("environmental_score_grade")
            or p.get("ecoscore_grade")
            or p.get("eco_score_grade")
            or ecoscore_data.get("grade")
        )
        ecoscore_score = next((v for v in (p.get("environmental_score_score"), p.get("ecoscore_score"),
            p.get("eco_score_numeric"), ecoscore_data.get("score")) if v is not None), None)

        nutriscore_grade = p.get("nutriscore_grade") or p.get("nutrition_grades") or p.get("nutrition_grade_fr")
        nutriscore_data = p.get("nutriscore_data") or {}
        nutriscore_score = p.get("nutriscore_score") if p.get("nutriscore_score") is not None else nutriscore_data.get("score")
        nova_group = p.get("nova_group")
        countries = p.get("countries_tags", [])
        nutriments = p.get("nutriments", {})
        ingredients_analysis_tags = p.get("ingredients_analysis_tags", [])
        allergens = p.get("allergens") or ""
        allergens_tags = [t.replace("en:", "").replace("-", " ").title() for t in (p.get("allergens_tags") or [])]
        additives_tags = [t.replace("en:", "").upper() for t in (p.get("additives_tags") or [])]
        quantity = str(p.get("quantity") or "").strip()
        if not quantity and p.get("product_quantity"):
            unit = str(p.get("product_quantity_unit") or "").strip()
            quantity = f"{p['product_quantity']} {unit}".strip()
        serving_size = p.get("serving_size") or ""
        variant = str(
            p.get("abbreviated_product_name")
            or p.get("generic_name_en")
            or p.get("generic_name")
            or ""
        ).strip()
        if variant.lower() == str(name).strip().lower():
            variant = ""

        eco_grade_norm = str(ecoscore_grade).strip().lower() if ecoscore_grade else ""
        if eco_grade_norm in ["a", "b", "c", "d", "e", "f"]:
            clean_eco_grade = eco_grade_norm
        elif eco_grade_norm == "not-applicable":
            clean_eco_grade = "not-applicable"
        else:
            clean_eco_grade = None

        nutri_norm = str(nutriscore_grade).strip().lower() if nutriscore_grade else ""
        if nutri_norm in ["a", "b", "c", "d", "e"]:
            clean_nutri_grade = nutri_norm.upper()
        elif nutri_norm == "not-applicable":
            clean_nutri_grade = "not-applicable"
        else:
            clean_nutri_grade = None

        registry_host = "world.openbeautyfacts.org" if "Beauty" in source_name else "world.openfoodfacts.org"
        source_url = f"https://{registry_host}/product/{barcode}"

        return {
            "barcode": barcode,
            "product_name": str(name).strip(),
            "variant": variant,
            "brand": str(brand).strip(),
            "category": str(category).strip(),
            "quantity": quantity,
            "serving_size": str(serving_size).strip(),
            "image_url": str(image_url).strip(),
            "ingredients_text": str(ingredients_text).strip(),
            "ingredients": cleaned_ingredients,
            "packaging": str(packaging).strip(),
            "packagings": packagings_list,
            "ecoscore_grade": clean_eco_grade,
            "ecoscore_score": int(ecoscore_score) if ecoscore_score is not None and str(ecoscore_score).isdigit() else None,
            "nutriscore_grade": clean_nutri_grade,
            "nutriscore_score": int(nutriscore_score) if nutriscore_score is not None and str(nutriscore_score).lstrip('-').isdigit() else None,
            "nova_group": int(nova_group) if nova_group is not None and str(nova_group).isdigit() else None,
            "countries": countries,
            "ecoscore_data": ecoscore_data,
            "nutriments": nutriments,
            "allergens": str(allergens).strip(),
            "allergens_tags": allergens_tags,
            "additives_tags": additives_tags,
            "ingredients_analysis_tags": ingredients_analysis_tags,
            "source": source_name,
            "source_url": source_url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }

    @classmethod
    def _clean_ingredients_list(cls, ingredients_raw: Any) -> List[Dict[str, Any]]:
        """
        Recursively parses and normalizes the ingredient tree while strictly
        separating manufacturer-declared `percent` from Open Food Facts
        automated `percent_estimate` values.
        """
        if not isinstance(ingredients_raw, list):
            return []

        results = []
        for item in ingredients_raw:
            if not isinstance(item, dict):
                continue
            text = item.get("text") or item.get("id", "").replace("en:", "").replace("-", " ").title()
            if not text:
                continue

            sub_items = cls._clean_ingredients_list(item.get("ingredients"))

            declared_val = cls._round_percent(item.get("percent"))
            estimated_val = cls._round_percent(item.get("percent_estimate"))
            basis = (
                "declared"
                if declared_val is not None
                else ("registry_estimate" if estimated_val is not None else "unspecified")
            )

            try:
                qty_g = float(item["quantity_g"]) if item.get("quantity_g") is not None else None
            except (ValueError, TypeError):
                qty_g = None

            results.append({
                "text": str(text).strip(),
                # Never promote percent_estimate into declared percent.
                "percent": declared_val,
                "declared_percent": declared_val,
                "estimated_percent": estimated_val,
                "percent_basis": basis,
                "quantity": str(item.get("quantity") or "").strip(),
                "quantity_g": qty_g,
                "vegan": item.get("vegan"),
                "vegetarian": item.get("vegetarian"),
                "from_palm_oil": item.get("from_palm_oil") == "yes",
                "sub_ingredients": sub_items,
            })
        return results

    @staticmethod
    def _round_percent(raw: Any) -> Optional[float]:
        if raw is None or isinstance(raw, bool):
            return None
        try:
            return round(float(raw), 2)
        except (ValueError, TypeError):
            return None
