"""
Polite, rate-limited enrichment script for 20 commonly purchased Indian products
and distinct SKU variants. Persists verified Open Food Facts (ODbL) records,
source URLs, and retrieval timestamps into app/data/verified_indian_products.json
so enriched records survive ephemeral container redeploys.
"""
import json
import os
import time
from app.services.open_food_facts_service import OpenFoodFactsService, ExternalAPITimeoutException

DATA_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "verified_indian_products.json")
)

TARGET_INDIAN_BARCODES = [
    # Distinct Maggi & Noodles variants
    "8901058851298",  # Maggi Noodles Masala 70g
    "8901058022193",  # Maggi Noodles 70g variant
    "8901058000269",  # Maggi Noodles 280g family pack
    "8901058000290",  # Maggi Noodles 70g (Nestlé)
    "8901058017687",  # Maggi 75g variant
    "89080153",       # Maggi Masala-ae-Magic 6g
    # Biscuits
    "8901719134845",  # Parle-G Biscuit 45g
    "8901719123870",  # Parle-G 250g
    "8901719131219",  # Parle-G 800g
    "8901719105913",  # Parle Hide & Seek 120g
    "8901719135248",  # Parle Krackjack
    "8901719129988",  # Parle Happy Happy
    "8901063139329",  # Britannia Bourbon 50g
    "8901063093522",  # Britannia Good Day Cashew 52.5g
    "8901063162914",  # Britannia Marie Gold 64g
    "8901063029255",  # Britannia Jimjam 57g
    # Dairy products
    "8901262260121",  # Amul Taaza Milky Milk 500ml
    "8901262010016",  # Amul Pasteurized Butter 100g
    "8901262200196",  # Amul Masti Spiced Buttermilk 200ml
    "8901262020046",  # Amul Pure Milk Cheese Slices
    "8906001023036",  # Gowardhan Pure Cow Ghee
    # Cereals & Flour
    "8901725121181",  # Aashirvaad Whole Wheat Flour 5kg
    "8901088213608",  # Saffola Oats 1kg
    "8901491702188",  # Quaker Oats
    "8901063338593",  # Britannia 100% Whole Wheat Brown Bread
    # Beverages
    "8901030779282",  # Lipton Green Tea 25 Bags
    "8901030535895",  # Bru Instant Coffee
    "8901764082405",  # Kinley Mineral Water 1L
    "8906017290040",  # Bisleri 1L
    "8901764092206",  # Maaza 600ml
    "8901764032912",  # Sprite 250ml
    "8901764042911",  # Thums Up
    "8904272600291",  # Storia 100% Tender Coconut Water 1L
    # Condiments
    "8901030699085",  # Kissan Tomato Ketchup 1kg
    "8901030897542",  # Kissan Fresh Tomato Ketchup
    "8904043901015",  # Tata Salt 1kg
    "8908010900070",  # Pintola All Natural Peanut Butter 1kg
    "8901030980053",  # Kissan Peanut Butter Crunchy
]


def _merge_record(existing: dict, fetched: dict) -> dict:
    merged = dict(existing)
    # Exact barcode verification
    if str(fetched.get("barcode") or "").strip() != str(existing.get("barcode") or "").strip():
        return merged

    # Preserve non-empty existing identity/description fields if fetched lacks them
    for key in (
        "product_name",
        "variant",
        "brand",
        "category",
        "quantity",
        "serving_size",
        "image_url",
        "ingredients_text",
        "packaging",
    ):
        val = fetched.get(key)
        if val is not None and str(val).strip():
            merged[key] = str(val).strip()

    # Structured lists/dicts & official score groups (replace with richer non-empty data)
    for key in (
        "ingredients",
        "packagings",
        "nutriments",
        "allergens_tags",
        "additives_tags",
        "ingredients_analysis_tags",
        "countries",
    ):
        val = fetched.get(key)
        if val:
            merged[key] = val

    if fetched.get("allergens"):
        merged["allergens"] = fetched["allergens"]

    # Keep score, grade, and ecoscore_data from the same fetched snapshot when present
    if any(fetched.get(k) is not None and fetched.get(k) != {} for k in ("ecoscore_grade", "ecoscore_score", "ecoscore_data")):
        merged["ecoscore_grade"] = fetched.get("ecoscore_grade")
        merged["ecoscore_score"] = fetched.get("ecoscore_score")
        merged["ecoscore_data"] = fetched.get("ecoscore_data") or {}

    if any(fetched.get(k) is not None for k in ("nutriscore_grade", "nutriscore_score")):
        merged["nutriscore_grade"] = fetched.get("nutriscore_grade")
        merged["nutriscore_score"] = fetched.get("nutriscore_score")

    if fetched.get("nova_group") is not None:
        merged["nova_group"] = fetched["nova_group"]

    merged["source"] = "Open Food Facts (ODbL) — Verified Indian Product"
    merged["source_url"] = fetched.get("source_url")
    merged["retrieved_at"] = fetched.get("retrieved_at")
    merged["license"] = "ODbL (Open Database License)"
    return merged


def main(force: bool = False):
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    updated = 0
    skipped = 0
    failed = 0
    for idx, barcode in enumerate(TARGET_INDIAN_BARCODES, start=1):
        existing = dataset.get(barcode)
        if not existing:
            print(f"[{idx}/{len(TARGET_INDIAN_BARCODES)}] {barcode}: skipped (not in seed)")
            continue
        if not force and existing.get("retrieved_at") and isinstance(existing.get("ingredients"), list):
            skipped += 1
            continue
        try:
            fetched = OpenFoodFactsService.fetch_by_barcode(barcode)
            if fetched and fetched.get("barcode") == barcode:
                dataset[barcode] = _merge_record(existing, fetched)
                updated += 1
                print(
                    f"[{idx}/{len(TARGET_INDIAN_BARCODES)}] {barcode}: enriched "
                    f"({dataset[barcode].get('product_name')} | qty={dataset[barcode].get('quantity')} "
                    f"| eco={dataset[barcode].get('ecoscore_grade')}:{dataset[barcode].get('ecoscore_score')} "
                    f"| nutri={dataset[barcode].get('nutriscore_grade')})",
                    flush=True,
                )
            else:
                print(f"[{idx}/{len(TARGET_INDIAN_BARCODES)}] {barcode}: not found on OFF", flush=True)
        except ExternalAPITimeoutException as e:
            failed += 1
            print(f"[{idx}/{len(TARGET_INDIAN_BARCODES)}] {barcode}: timeout/unavailable ({e})", flush=True)
        if idx < len(TARGET_INDIAN_BARCODES):
            time.sleep(1.5)  # Polite pacing to respect OFF rate limits

    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(dataset, f, indent=2, ensure_ascii=False)
    print(f"\nDone. Enriched={updated}, Skipped={skipped}, Unavailable={failed}, TotalRecords={len(dataset)}")


if __name__ == "__main__":
    main()
