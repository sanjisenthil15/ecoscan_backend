from typing import Dict, Any, Optional, List
import re
import math

class SustainabilityEngine:
    """
    Evaluates sustainability transparently with strict data provenance:
    - DIRECT_PRODUCT: Exact product-specific measured data
    - OFFICIAL_CALCULATED: Official calculated Agribalyse LCA value
    - CATEGORY_LCA_BASELINE: Category-level lifecycle benchmark (with clear disclaimer)
    - UNAVAILABLE: Truthfully declared when reliable data is missing
    """

    # Packaging regex to filter out date stamps, batch/lot codes, and non-packaging noise
    DATE_OR_NON_PACKAGING_PATTERN = re.compile(
        r'(?:'
        r'\b(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\b'
        r'|\b\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s*(?:\d{2,4})?\b'
        r'|\b20\d{2}\b|\b19\d{2}\b'
        r'|\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b'
        r'|\b(?:mfg|mfd|exp|expiry|batch|pkd|packed|best before|use by|lot|bbd)\b'
        r')',
        re.IGNORECASE
    )

    HIGH_RECYCLABILITY_TERMS = [
        "glass", "verre", "bocal", "paper", "paperboard", "cardboard", "carton",
        "aluminium", "aluminum", "tin", "metal", "steel", "can", "tetra pak", "tetrapak"
    ]

    MODERATE_RECYCLABILITY_TERMS = [
        "pet", "hdpe", "ldpe", "polypropylene", "pp", "mono-layer", "monolayer",
        "plastic", "plastique", "kunststoff", "bouteille", "bottle", "tub", "tray",
        "pouch", "sachet", "box", "boîte", "pot", "wrap", "bag", "packet", "wrapper", "film", "flowpack"
    ]

    LOW_RECYCLABILITY_TERMS = [
        "multi-layer", "metallized", "multilayer", "foil packet", "bopp", "bopp/pe",
        "composites", "7 other", "other plastic"
    ]

    @classmethod
    def is_valid_packaging(cls, packaging_text: Optional[str]) -> bool:
        if not packaging_text:
            return False
        cleaned = str(packaging_text).strip().lower()
        if cleaned in ["", "not available", "not specified", "packaging details not specified", "unknown packaging", "unknown"]:
            return False
        if cls.DATE_OR_NON_PACKAGING_PATTERN.search(cleaned):
            return False
        all_terms = cls.HIGH_RECYCLABILITY_TERMS + cls.MODERATE_RECYCLABILITY_TERMS + cls.LOW_RECYCLABILITY_TERMS
        return any(term in cleaned for term in all_terms)

    @classmethod
    def evaluate(cls, raw_product: Dict[str, Any]) -> Dict[str, Any]:
        # ==============================================================
        # 1. Environmental Score / Eco-Score (Authentic preservation - NO arbitrary score fabrication)
        # ==============================================================
        ecoscore_data = raw_product.get("ecoscore_data") or {}
        raw_eco_score = next((v for v in (
            raw_product.get("ecoscore_score"), raw_product.get("eco_score_numeric"),
            raw_product.get("eco_score"), ecoscore_data.get("score")) if v is not None), None)
        eco_grade = (
            raw_product.get("ecoscore_grade")
            or raw_product.get("eco_score_grade")
            or ecoscore_data.get("grade")
        )

        eco_score_num: Optional[int] = None
        eco_provenance: str = "unavailable"
        eco_provenance_label: str = "Unavailable"
        eco_explanation: str = "Environmental score not available for this exact product in current trusted registries."

        # Clean grade (supports Open Food Facts A-F plus not-applicable)
        clean_grade: Optional[str] = None
        raw_grade_norm = str(eco_grade).strip().lower() if eco_grade else ""
        if raw_grade_norm in ["a", "b", "c", "d", "e", "f"]:
            clean_grade = raw_grade_norm
        elif raw_grade_norm == "not-applicable":
            clean_grade = "not-applicable"

        # Strict numeric score: ONLY accept officially provided integer score
        if raw_eco_score is not None:
            try:
                parsed_val = int(raw_eco_score)
                if not isinstance(raw_eco_score, bool) and float(raw_eco_score) == parsed_val and 0 <= parsed_val <= 100:
                    eco_score_num = parsed_val
            except (ValueError, TypeError, OverflowError):
                eco_score_num = None

        if clean_grade == "not-applicable":
            eco_score_num = None
            eco_provenance = "not_applicable"
            eco_provenance_label = "Not applicable"
            eco_explanation = "Environmental Score (Green-Score) is marked not applicable for this product category in Open Food Facts (e.g., bottled water, beverages, or single-mineral seasonings)."
        elif clean_grade and eco_score_num is not None:
            eco_provenance = "official_calculated"
            eco_provenance_label = "Official calculated value"
            eco_explanation = f"Source-reported Environmental Score ({eco_score_num}/100, Grade {clean_grade.upper()}) provided by Open Food Facts / Agribalyse."
        elif clean_grade and eco_score_num is None:
            # ONLY grade is published, DO NOT invent a numeric score!
            eco_provenance = "official_grade_only"
            eco_provenance_label = "Official Grade (Score not published)"
            eco_explanation = f"Official Environmental Grade {clean_grade.upper()} provided by Open Food Facts. Numerical sub-score is not published for this SKU."
        elif not clean_grade and eco_score_num is not None:
            eco_provenance = "official_calculated"
            eco_provenance_label = "Official calculated value"
            eco_explanation = f"Source-reported Environmental Score ({eco_score_num}/100) provided by the product registry."
            # Do not derive a grade using unversioned or invented thresholds.
        else:
            clean_grade = None
            eco_score_num = None
            eco_provenance = "unavailable"
            eco_provenance_label = "Unavailable"
            eco_explanation = "Environmental score is not available for this exact product in public databases."

        # ==============================================================
        # 2. Packaging Recyclability Evaluation
        # ==============================================================
        packaging_text = (
            raw_product.get("packaging")
            or raw_product.get("packaging_text")
            or ""
        )
        pack_lower = str(packaging_text).strip().lower()

        # Check if packagings list provides packaging materials
        if (not pack_lower or not cls.is_valid_packaging(pack_lower)) and isinstance(raw_product.get("packagings"), list):
            pack_list = raw_product["packagings"]
            materials = []
            for p_item in pack_list:
                if isinstance(p_item, dict):
                    m = p_item.get("material", {})
                    if isinstance(m, dict) and m.get("id"):
                        materials.append(m["id"].replace("en:", "").replace("-", " "))
                    elif isinstance(m, str) and m:
                        materials.append(m.replace("en:", "").replace("-", " "))
            if materials:
                candidate_text = ", ".join(materials)
                if cls.is_valid_packaging(candidate_text):
                    pack_lower = candidate_text.lower()
                    packaging_text = candidate_text.title()

        if not cls.is_valid_packaging(pack_lower):
            recyclability = {
                "value": "Not available",
                "status": "unavailable",
                "provenance_label": "Unavailable",
                "methodology": "Packaging material specification is not declared on packaging or database."
            }
        elif any(term in pack_lower for term in cls.LOW_RECYCLABILITY_TERMS):
            recyclability = {"value": "Composite material declared; check local disposal", "status": "methodology_calculated",
                "provenance_label": "Material classification", "methodology": "Multilayer or composite declared. Actual recyclability depends on local collection and processing."}
        elif cls.is_valid_packaging(pack_lower):
            recyclability = {"value": "Check local recycling rules", "status": "methodology_calculated",
                "provenance_label": "Packaging declaration", "methodology": "Material or shape reported; a recycling rate cannot be inferred from this alone."}
        else:
            recyclability = {
                "value": "Not available",
                "status": "unavailable",
                "provenance_label": "Unavailable",
                "methodology": "Packaging material specification is not declared on packaging or database."
            }

        # ==============================================================
        # 3. Palm Oil, Vegan, and Vegetarian Analysis
        # ==============================================================
        ingredients_text = str(raw_product.get("ingredients_text") or "").strip()
        analysis_tags = raw_product.get("ingredients_analysis_tags") or []
        
        # Palm oil check
        palm_oil_free: Optional[bool] = None
        if "en:palm-oil" in analysis_tags:
            palm_oil_free = False
        elif "en:palm-oil-free" in analysis_tags:
            palm_oil_free = True
        elif re.search(r"\bpalm oil\b", ingredients_text.lower()):
            palm_oil_free = False
        # Absence of a word is not proof of a palm-oil-free formulation.

        # Vegan check
        vegan: Optional[bool] = None
        if "en:vegan" in analysis_tags:
            vegan = True
        elif "en:non-vegan" in analysis_tags:
            vegan = False

        # Vegetarian check
        vegetarian: Optional[bool] = None
        if "en:vegetarian" in analysis_tags:
            vegetarian = True
        elif "en:non-vegetarian" in analysis_tags:
            vegetarian = False

        # ==============================================================
        # 4. Carbon Footprint (Strict Source Provenance - NO FAKE NUMBERS)
        # ==============================================================
        agribalyse = ecoscore_data.get("agribalyse") or {}
        co2_total = agribalyse.get("co2_total")

        try:
            co2_val = float(co2_total)
        except (ValueError, TypeError, OverflowError):
            co2_val = float("nan")
        if math.isfinite(co2_val) and co2_val >= 0:
            reference = agribalyse.get("name_en") or agribalyse.get("code") or "Food category"
            version = agribalyse.get("version") or "not supplied"
            carbon_metric = {
                "value": f"{co2_val:.2f} kg CO2e/kg",
                "numeric_value": co2_val, "unit": "kg CO2e/kg",
                "type": "CATEGORY_LCA_BASELINE", "status": "category_baseline",
                "provenance_label": "Agribalyse category estimate",
                "methodology": f"Reference: {reference}; Agribalyse {version}. Generic lifecycle model, not this brand's measured emissions.",
                "confidence": "reference", "source": "ADEME Agribalyse / Open Food Facts",
                "source_url": "https://agribalyse.ademe.fr/",
                "reference_code": agribalyse.get("code"), "reference_version": version,
            }
        else:
            carbon_metric = {
                "value": "Not available", "unit": "", "type": "UNAVAILABLE",
                "status": "unavailable", "provenance_label": "Unavailable",
                "methodology": "A reliable lifecycle carbon reference was not supplied.",
                "confidence": "unavailable", "source": "Unavailable"
            }

        # ==============================================================
        # 5. Water Impact (Strict Water Footprint Network Baselines Only)
        # ==============================================================
        water_metric = cls._evaluate_water_reference(raw_product)

        # ==============================================================
        # 6. Nutri-Score & NOVA
        # ==============================================================
        nutriscore_grade = None
        nutriscore_status = "unavailable"
        nutri = raw_product.get("nutriscore_grade") or raw_product.get("nutrition_grade")
        nutri_norm = str(nutri).strip().lower() if nutri else ""
        source_lower = str(raw_product.get("source") or "").lower()
        if nutri_norm in ["a", "b", "c", "d", "e"]:
            nutriscore_grade = nutri_norm.upper()
            nutriscore_status = "official_published"
        elif nutri_norm == "not-applicable" or "beauty" in source_lower:
            nutriscore_grade = "Not applicable"
            nutriscore_status = "not_applicable"

        raw_nutri_score = raw_product.get("nutriscore_score") if raw_product.get("nutriscore_score") is not None else (raw_product.get("nutriscore_data") or {}).get("score")
        try:
            nutriscore_score = int(raw_nutri_score) if raw_nutri_score is not None else None
        except (ValueError, TypeError, OverflowError):
            nutriscore_score = None

        nova = raw_product.get("nova_group")
        try:
            nova_group = int(nova) if nova is not None and int(nova) in [1, 2, 3, 4] else None
        except (ValueError, TypeError, OverflowError):
            nova_group = None

        return {
            "eco_score_grade": clean_grade,
            "eco_score_numeric": eco_score_num,
            "eco_score_provenance": eco_provenance,
            "eco_score_provenance_label": eco_provenance_label,
            "eco_score_explanation": eco_explanation,
            "carbon_footprint": carbon_metric,
            "water_usage": water_metric,
            "packaging_recyclability": recyclability,
            "palm_oil_free": palm_oil_free,
            "vegan": vegan,
            "vegetarian": vegetarian,
            "nutriscore_grade": nutriscore_grade,
            "nutriscore_status": nutriscore_status,
            "nutriscore_score": nutriscore_score,
            "nova_group": nova_group
        }

    @classmethod
    def _evaluate_water_reference(cls, raw_product: Dict[str, Any]) -> Dict[str, Any]:
        """
        Matches strictly verified single-ingredient or primary-commodity staples against
        published Water Footprint Network benchmarks (Mekonnen & Hoekstra, 2011/2012).
        Never guesses or fabricates water numbers for multi-ingredient processed foods.
        """
        category = str(raw_product.get("category") or "").strip().lower()
        ingredients = str(raw_product.get("ingredients_text") or "").strip().lower()
        name = str(raw_product.get("product_name") or "").strip().lower()

        if category == "whole wheat flours" and ingredients in ("whole wheat", "100% whole wheat", "whole wheat flour"):
            return {
                "value": "1,849 L/kg",
                "numeric_value": 1849,
                "unit": "L/kg",
                "type": "CATEGORY_LCA_BASELINE",
                "status": "category_baseline",
                "provenance_label": "Global wheat-flour reference",
                "methodology": "Global average for wheat flour, 1996–2005: green 1,292; blue 347; grey 210 L/kg. Not measured for this SKU or its factory.",
                "confidence": "reference",
                "source": "Mekonnen & Hoekstra (2011), Table 3",
                "source_url": "https://www.waterfootprint.org/resources/Mekonnen-Hoekstra-2011-WaterFootprintCrops.pdf",
                "reference_version": "1996–2005",
                "components": {"green": 1292, "blue": 347, "grey": 210},
            }

        if ("rolled oats" in category or category == "oats") and (
            "rolled oats" in ingredients or "100% oats" in ingredients or ingredients in ("oats", "wholegrain oats")
        ):
            return {
                "value": "2,416 L/kg",
                "numeric_value": 2416,
                "unit": "L/kg",
                "type": "CATEGORY_LCA_BASELINE",
                "status": "category_baseline",
                "provenance_label": "Global rolled-oats reference",
                "methodology": "Global average for rolled or flaked oat grains, 1996–2005: green 1,998; blue 245; grey 173 L/kg. Not measured for this SKU or its factory.",
                "confidence": "reference",
                "source": "Mekonnen & Hoekstra (2011), Table 3",
                "source_url": "https://www.waterfootprint.org/resources/Mekonnen-Hoekstra-2011-WaterFootprintCrops.pdf",
                "reference_version": "1996–2005",
                "components": {"green": 1998, "blue": 245, "grey": 173},
            }

        if (
            ("pasteurised milk" in category or "whole pasteurised milks" in category or category == "milks")
            and "milk" in ingredients
            and not any(bad in (name + " " + ingredients) for bad in ("chocolate", "cocoa", "sugar", "almond", "soy", "oat"))
        ):
            return {
                "value": "1,020 L/kg",
                "numeric_value": 1020,
                "unit": "L/kg",
                "type": "CATEGORY_LCA_BASELINE",
                "status": "category_baseline",
                "provenance_label": "Global cow-milk reference",
                "methodology": "Global average water footprint for cow milk, 1996–2005 (predominantly feed-crop green water). Category benchmark, not measured for this dairy plant or SKU.",
                "confidence": "reference",
                "source": "Mekonnen & Hoekstra (2012), Ecosystems",
                "source_url": "https://www.waterfootprint.org/resources/Mekonnen-Hoekstra-2012-WaterFootprintFarmAnimalProducts.pdf",
                "reference_version": "1996–2005",
            }

        if (
            ("peanut butter" in category or "nut butters" in category or "beurres de fruits à coques" in category)
            and any(p in ingredients for p in ("peanuts (100%)", "100% roasted peanuts", "roasted peanuts (100%)"))
        ):
            return {
                "value": "3,974 L/kg",
                "numeric_value": 3974,
                "unit": "L/kg",
                "type": "CATEGORY_LCA_BASELINE",
                "status": "category_baseline",
                "provenance_label": "Global shelled-groundnut reference",
                "methodology": "Global average for shelled groundnuts (primary agricultural ingredient for 100% peanut butter), 1996–2005: green 3,526; blue 214; grey 234 L/kg. Excludes factory roasting/packaging water.",
                "confidence": "reference",
                "source": "Mekonnen & Hoekstra (2011), Table 3",
                "source_url": "https://www.waterfootprint.org/resources/Mekonnen-Hoekstra-2011-WaterFootprintCrops.pdf",
                "reference_version": "1996–2005",
                "components": {"green": 3526, "blue": 214, "grey": 234},
            }

        return {
            "value": "Product-specific water impact unavailable",
            "unit": "",
            "type": "UNAVAILABLE",
            "status": "unavailable",
            "provenance_label": "Unavailable",
            "methodology": "No reviewed water-footprint measurement or exact single-commodity reference matched this product.",
            "confidence": "unavailable",
            "source": "Unavailable",
        }
