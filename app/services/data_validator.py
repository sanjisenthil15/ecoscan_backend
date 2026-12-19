"""
Generalized, category-aware product data validation layer.

Traces and flags implausible nutrition values, defaulted zeros, unit mismatches,
registry-estimated ingredient proportions masquerading as exact declarations,
implausible additive/fortificant concentrations, and OCR parsing artifacts across
all product categories. Preserves raw source values for traceability.
"""
import math
import re
from typing import Any, Dict, List, Optional, Tuple


ADDITIVE_OR_TRACE_PATTERN = re.compile(
    r"(?:"
    r"\be\s*\d{3,4}[a-z]?\b"
    r"|\bins\s*\d{3,4}[a-z]?\b"
    r"|\b(?:potassium\s+iodate|potassium\s+iodide|iodate|ferrocyanide)\b"
    r"|\b(?:permitted\s+natural\s+colou?r|colou?r(?:ing)?|flavour(?:ing)?|flavor(?:ing)?)\b"
    r"|\b(?:preservative|emulsifier|acidity\s+regulator|humectant|raising\s+agent)\b"
    r"|\b(?:thickener|antioxidant|stabiliz(?:er|ing)|sweetener|anticaking|anti-caking)\b"
    r"|\b(?:ferric\s+pyrophosphate|calcium\s+carbonate|salts?\s+of\s+sodium|magnesium)\b"
    r")",
    re.IGNORECASE,
)

PARSE_ARTIFACT_PATTERN = re.compile(
    r"^(?:[a-z]|and\s+\d{3,4}[a-z]?|\d{1,4})$",
    re.IGNORECASE,
)


class ProductDataValidator:
    """Category-aware plausibility and provenance validator for product records."""

    @classmethod
    def classify_category(cls, raw_product: Dict[str, Any]) -> str:
        category = str(raw_product.get("category") or raw_product.get("categories") or "").lower()
        tags = " ".join(str(t).lower() for t in (raw_product.get("categories_tags") or []))
        name = str(raw_product.get("product_name") or "").lower()
        ingredients_text = str(raw_product.get("ingredients_text") or "").lower()
        source = str(raw_product.get("source") or "").lower()
        combined = f"{category} {tags} {name}"

        if "beauty" in source or any(t in combined for t in ("cosmetic", "shampoo", "soap", "lotion", "skin care")):
            return "non_food"
        if any(t in combined for t in ("table salt", "sea salt", "rock salt", "iodised salt", "iodized salt", "tata salt")) or (
            "salt" in category and "salted" not in category and "snack" not in category
        ):
            return "table_salt"
        if any(t in combined for t in ("mineral water", "drinking water", "spring water", "waters", "bisleri", "kinley")) and not any(
            s in combined for s in ("carbonated", "cola", "soda", "coconut", "energy", "sweetened", "sugar")
        ):
            return "water"
        if any(t in combined for t in ("butter fat", "butters", "ghee", "cooking oil", "vegetable oil", "olive oil")) and "peanut" not in combined:
            return "oil_butter_ghee"
        if any(t in combined for t in ("whole pasteurised milk", "pasteurised milk", "toned milk", "milks")) and not any(
            s in combined for s in ("chocolate", "milkshake", "ice cream", "condensed", "powder")
        ):
            return "dairy_milk"
        if any(t in combined for t in ("instant noodle", "noodles", "pasta", "vermicelli")):
            return "noodles_pasta"
        if any(t in combined for t in ("biscuit", "cookie", "wafer", "rusk", "cracker")):
            return "biscuits_cookies"
        if any(t in combined for t in ("wheat flour", "flours", "rolled oats", "oats", "cereal", "bread")):
            return "cereal_oats_flour"
        if any(t in combined for t in ("ketchup", "sauce", "condiment", "peanut butter", "nut butter", "spice", "masala", "jam", "spread")):
            return "condiment_sauce"
        if any(t in combined for t in ("cola", "soda", "beverage", "juice", "tea", "coffee", "buttermilk", "yogurt drink", "energy drink")):
            return "beverage"
        if "edible common salt" in ingredients_text and len(ingredients_text) < 120:
            return "table_salt"
        return "general_food"

    @classmethod
    def validate_nutriments(
        cls,
        formatted_nutriments: Dict[str, Dict[str, Any]],
        raw_nutriments: Dict[str, Any],
        raw_product: Dict[str, Any],
        category_bucket: Optional[str] = None,
    ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
        bucket = category_bucket or cls.classify_category(raw_product)
        warnings: List[str] = []

        # Deep copy so raw values can be preserved while invalid display values are withheld.
        validated: Dict[str, Dict[str, Any]] = {}
        flagged_keys: Dict[str, str] = {}

        for key, entry in formatted_nutriments.items():
            raw_100 = entry.get("per_100g")
            raw_serv = entry.get("per_serving")
            validated[key] = {
                "per_100g": raw_100,
                "per_serving": raw_serv,
                "raw_per_100g": raw_100,
                "raw_per_serving": raw_serv,
                "unit": entry.get("unit", ""),
                "status": "valid" if (raw_100 is not None or raw_serv is not None) else "unavailable",
                "validation_note": None,
            }

        def flag(nutrient_key: str, reason: str):
            if nutrient_key in validated and (
                validated[nutrient_key]["raw_per_100g"] is not None
                or validated[nutrient_key]["raw_per_serving"] is not None
            ):
                validated[nutrient_key]["per_100g"] = None
                validated[nutrient_key]["per_serving"] = None
                validated[nutrient_key]["status"] = "needs_verification"
                validated[nutrient_key]["validation_note"] = reason
                flagged_keys[nutrient_key] = reason

        def v100(k: str) -> Optional[float]:
            return validated.get(k, {}).get("raw_per_100g")

        # 1. Physical bounds per 100g
        for key in ("fat", "saturated_fat", "carbohydrates", "sugars", "fiber", "proteins", "salt", "sodium"):
            val = v100(key)
            if val is not None and val > 100.0:
                flag(
                    key,
                    f"Reported {key.replace('_', ' ')} ({val} g/100g) exceeds 100 g/100g physical limit (possible mg/g unit error).",
                )

        kcal = v100("energy_kcal")
        kj = v100("energy_kj")
        if kcal is not None and kcal > 950.0:
            flag("energy_kcal", f"Reported energy ({kcal} kcal/100g) exceeds physical density of pure fat (~900 kcal/100g).")
        if kj is not None and kj > 4000.0:
            flag("energy_kj", f"Reported energy ({kj} kJ/100g) exceeds physical upper bound (~3800 kJ/100g).")

        # 2. Sub-component bounds
        fat = v100("fat")
        sat = v100("saturated_fat")
        if fat is not None and sat is not None and sat > fat + 0.5:
            msg = f"Saturated fat ({sat} g) exceeds total fat ({fat} g); data requires verification."
            flag("saturated_fat", msg)
            flag("fat", msg)

        carb = v100("carbohydrates")
        sug = v100("sugars")
        if carb is not None and sug is not None and sug > carb + 0.5:
            msg = f"Sugars ({sug} g) exceed total carbohydrates ({carb} g); data requires verification."
            flag("sugars", msg)
            flag("carbohydrates", msg)

        # 3. Salt vs Sodium chemical consistency (salt ≈ 2.5 * sodium)
        salt = v100("salt")
        sodium = v100("sodium")
        if (
            salt is not None
            and sodium is not None
            and salt <= 100.0
            and sodium <= 100.0
            and (salt > 0.1 or sodium > 0.1)
        ):
            if sodium == 0 or salt == 0 or not (1.5 <= (salt / sodium) <= 3.5):
                msg = f"Salt ({salt} g) and sodium ({sodium} g) are inconsistent (expected salt ≈ 2.5 × sodium)."
                flag("salt", msg)
                flag("sodium", msg)

        # 4. Macronutrient vs Energy plausibility
        prot = v100("proteins")
        if kcal is not None and kcal <= 950.0 and prot is not None and carb is not None and fat is not None:
            if prot <= 100.0 and carb <= 100.0 and fat <= 100.0:
                atwater_kcal = 4.0 * prot + 4.0 * carb + 9.0 * fat
                if atwater_kcal > 120.0 and kcal == 0.0:
                    flag(
                        "energy_kcal",
                        "Energy reported as 0 kcal despite substantial declared macronutrients; data requires verification.",
                    )

        if kcal is not None and kj is not None and kcal > 20.0 and kj > 80.0 and kcal <= 950.0 and kj <= 4000.0:
            expected_kj = kcal * 4.184
            if abs(kj - expected_kj) / max(kj, 1.0) > 0.35:
                msg = f"Energy values ({kcal} kcal vs {kj} kJ) diverge from 1 kcal ≈ 4.184 kJ."
                flag("energy_kcal", msg)
                flag("energy_kj", msg)

        # 5. All-zeros defaulted nutrition detection (excludes zero-macro categories like water & pure salt)
        core_keys = ["energy_kcal", "fat", "carbohydrates", "proteins", "salt"]
        core_vals = [v100(k) for k in core_keys]
        if (
            bucket not in ("water", "table_salt", "non_food")
            and all(v is not None for v in core_vals)
            and all(v == 0.0 for v in core_vals)
        ):
            msg = "All macronutrients and energy are reported as 0 in source registry, indicating likely defaulted empty fields."
            for k in core_keys + ["saturated_fat", "sugars", "sodium"]:
                flag(k, msg)

        # 6. Category-aware plausibility checks
        if bucket == "table_salt":
            if salt is not None and salt < 50.0:
                flag(
                    "salt",
                    f"Table salt reports {salt} g/100g salt (expected ~95–99 g/100g); data requires verification against package label.",
                )
            if sodium is not None and sodium < 20.0:
                flag(
                    "sodium",
                    f"Table salt reports {sodium} g/100g sodium (expected ~37–39 g/100g); data requires verification against package label.",
                )
            raw_iodine = raw_nutriments.get("iodine_100g")
            try:
                iodine_val = float(raw_iodine) if raw_iodine is not None else None
            except (ValueError, TypeError):
                iodine_val = None
            if iodine_val is not None and math.isfinite(iodine_val) and iodine_val > 0.05:
                warnings.append(
                    f"Source registry reports implausible iodine ({iodine_val} g/100g; likely mg/ppm unit error) — data requires verification."
                )

        elif bucket == "oil_butter_ghee":
            if fat is not None and fat < 50.0:
                flag("fat", f"Fat-based dairy/oil product reports implausibly low fat ({fat} g/100g).")
            if kcal is not None and kcal < 400.0:
                flag("energy_kcal", f"Fat-based dairy/oil product reports implausibly low energy ({kcal} kcal/100g).")

        elif bucket == "dairy_milk":
            if kcal is not None and (kcal == 0.0 or kcal > 150.0):
                flag("energy_kcal", f"Fluid milk reports implausible energy ({kcal} kcal/100ml).")
            if fat is not None and fat > 15.0:
                flag("fat", f"Fluid milk reports implausible fat ({fat} g/100ml).")

        elif bucket in ("noodles_pasta", "biscuits_cookies", "cereal_oats_flour"):
            if kcal is not None and kcal < 150.0:
                flag("energy_kcal", f"Grain/baked product reports implausibly low energy ({kcal} kcal/100g).")
            if carb is not None and carb == 0.0:
                flag("carbohydrates", "Grain/baked product reports 0 g carbohydrates; data requires verification.")

        # Cross-check declared salt in ingredients against 0 g reported salt/sodium
        ing_text_lower = str(raw_product.get("ingredients_text") or "").lower()
        if (
            bucket not in ("water", "table_salt", "non_food")
            and re.search(r"\b(?:iodised\s+|iodized\s+|common\s+)?salt\b", ing_text_lower)
            and "unsalted" not in ing_text_lower
        ):
            if salt is not None and salt == 0.0:
                flag("salt", "Ingredients declare salt, yet nutrition table reports 0 g salt; data requires verification.")
            if sodium is not None and sodium == 0.0:
                flag("sodium", "Ingredients declare salt, yet nutrition table reports 0 g sodium; data requires verification.")

        elif bucket == "water":
            for k in ("energy_kcal", "fat", "carbohydrates", "proteins", "salt"):
                val = v100(k)
                if val is not None and val > 0.5:
                    flag(k, f"Bottled water reports implausible {k.replace('_', ' ')} ({val}).")

        # Deduplicate warnings while preserving insertion order
        for reason in flagged_keys.values():
            if reason not in warnings:
                warnings.append(reason)

        return validated, warnings

    @classmethod
    def validate_ingredients(
        cls,
        ingredients_list: List[Dict[str, Any]],
        raw_product: Dict[str, Any],
        category_bucket: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        bucket = category_bucket or cls.classify_category(raw_product)
        warnings: List[str] = []

        if not isinstance(ingredients_list, list) or not ingredients_list:
            return [], warnings

        def add_warning(msg: str):
            if msg not in warnings:
                warnings.append(msg)

        # Check top-level estimated/declared percentage sum
        top_declared_sum = 0.0
        top_estimated_sum = 0.0
        for item in ingredients_list:
            if not isinstance(item, dict):
                continue
            dp = cls._to_float(item.get("declared_percent"))
            ep = cls._to_float(item.get("estimated_percent"))
            if dp is not None:
                top_declared_sum += dp
            if ep is not None:
                top_estimated_sum += ep

        sum_exceeds_100 = top_estimated_sum > 105.0 or top_declared_sum > 105.0
        if sum_exceeds_100:
            add_warning(
                "Registry ingredient percentages sum above 100% and require verification."
            )

        def validate_node(item: Dict[str, Any], is_top_level: bool = True) -> Dict[str, Any]:
            text = str(item.get("text") or "").strip()
            declared_pct = cls._to_float(item.get("declared_percent"))
            # Note: legacy JSON files might still have only "percent" if not yet re-enriched,
            # so only treat item["percent"] as declared when percent_basis == "declared" or
            # percent_estimate was NOT the source.
            if declared_pct is None and item.get("percent_basis") == "declared":
                declared_pct = cls._to_float(item.get("percent"))

            estimated_pct = cls._to_float(item.get("estimated_percent"))
            if estimated_pct is None and item.get("percent_basis") in (None, "registry_estimate"):
                # Legacy un-migrated record fallback: treat raw "percent" conservatively as registry_estimate
                # unless explicitly marked declared.
                legacy_pct = cls._to_float(item.get("percent"))
                if legacy_pct is not None and declared_pct is None:
                    estimated_pct = legacy_pct

            qty_str = str(item.get("quantity") or "").strip()
            qty_g = cls._to_float(item.get("quantity_g"))

            sub_raw = item.get("sub_ingredients") or item.get("ingredients") or []
            sub_validated = [
                validate_node(sub, is_top_level=False)
                for sub in sub_raw
                if isinstance(sub, dict)
            ]

            status = "unspecified"
            basis = "unspecified"
            note: Optional[str] = None
            raw_est = estimated_pct
            raw_decl = declared_pct

            # Validate parse fragments
            if PARSE_ARTIFACT_PATTERN.match(text):
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = f"Ingredient token '{text}' appears to be an OCR/parsing fragment."
                declared_pct = None
                estimated_pct = None
                add_warning(
                    "Some ingredient tokens appear fragmented from automated label parsing and require verification."
                )

            # Validate bounds
            if declared_pct is not None and not (0.0 <= declared_pct <= 100.0):
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = f"Declared percentage ({declared_pct}%) is outside 0–100%."
                declared_pct = None
                add_warning(note)

            if estimated_pct is not None and not (0.0 <= estimated_pct <= 100.0):
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = f"Registry-estimated percentage ({estimated_pct}%) is outside 0–100% and was withheld."
                estimated_pct = None
                add_warning(note)

            # Check quantity_g vs percentage contradiction (e.g., 2 mg / 0.002 g vs 21.05%)
            active_pct = declared_pct if declared_pct is not None else estimated_pct
            if active_pct is not None and qty_g is not None and qty_g < 0.05 and active_pct > 1.0:
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = (
                    f"Declared trace quantity ({qty_str or f'{qty_g} g'}) contradicts "
                    f"registry proportion ({active_pct}%); data requires verification."
                )
                declared_pct = None
                estimated_pct = None
                add_warning(note)

            # Check implausible additive / fortificant / trace mineral proportions
            active_pct = declared_pct if declared_pct is not None else estimated_pct
            if active_pct is not None and ADDITIVE_OR_TRACE_PATTERN.search(text) and active_pct > 2.0:
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = (
                    f"Implausible additive/trace-component concentration ({text}: {active_pct}%) "
                    f"from registry estimation; data requires verification."
                )
                if declared_pct is None:
                    estimated_pct = None
                else:
                    declared_pct = None
                add_warning(note)

            # Table salt primary ingredient plausibility check
            if (
                bucket == "table_salt"
                and is_top_level
                and "salt" in text.lower()
                and active_pct is not None
                and active_pct < 90.0
            ):
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = (
                    f"Registry-estimated primary salt proportion ({active_pct}%) is implausible "
                    f"for table salt; data requires verification."
                )
                if declared_pct is None:
                    estimated_pct = None
                else:
                    declared_pct = None
                add_warning(note)

            # Suppress top-level estimates if sum exceeds 105%
            if is_top_level and sum_exceeds_100 and declared_pct is None and estimated_pct is not None:
                status = "needs_verification"
                basis = "flagged_unreliable"
                note = note or "Registry-estimated percentages sum above 100% and were withheld."
                estimated_pct = None

            if status != "needs_verification":
                if declared_pct is not None:
                    status = "valid"
                    basis = "declared"
                elif estimated_pct is not None:
                    status = "estimated"
                    basis = "registry_estimate"

            return {
                "text": text,
                # Legacy "percent" ONLY carries verified/declared manufacturer percentages (never estimates).
                "percent": declared_pct,
                "declared_percent": declared_pct,
                "estimated_percent": estimated_pct,
                "raw_percent": raw_decl,
                "raw_percent_estimate": raw_est,
                "percent_basis": basis,
                "validation_status": status,
                "validation_note": note,
                "quantity": qty_str,
                "quantity_g": qty_g,
                "vegan": item.get("vegan"),
                "vegetarian": item.get("vegetarian"),
                "from_palm_oil": bool(item.get("from_palm_oil")),
                "sub_ingredients": sub_validated,
            }

        validated_items = [
            validate_node(item, is_top_level=True)
            for item in ingredients_list
            if isinstance(item, dict)
        ]

        if any(i.get("percent_basis") == "registry_estimate" for i in validated_items):
            add_warning(
                "Some ingredient percentages are automated Open Food Facts estimates rather than manufacturer-declared values."
            )

        return validated_items, warnings

    @staticmethod
    def _to_float(val: Any) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
            return round(f, 2) if math.isfinite(f) else None
        except (ValueError, TypeError):
            return None
