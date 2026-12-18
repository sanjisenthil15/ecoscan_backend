"""Audit the current seed plus persisted enrichment, using a local-only path."""
import json
from app.services.product_retrieval_service import ProductRetrievalService


def main():
    all_products = ProductRetrievalService._load_all_datasets()
    coverage = dict(
        products=len(all_products),
        environmental_grade=0,
        environmental_not_applicable=0,
        environmental_score=0,
        carbon_reference=0,
        water_reference=0,
        nutriscore_grade=0,
        nutriscore_not_applicable=0,
        nutrition_facts=0,
        packaging=0,
        ingredients=0,
        quantity=0,
        retrieved_timestamp=0,
    )
    for barcode in all_products:
        record = ProductRetrievalService.get_product(barcode)
        if not record:
            continue
        prod = record["product"]
        env = record["environment"]
        nutrition = record["nutrition"]
        if env["grade"] in ["a", "b", "c", "d", "e", "f"]:
            coverage["environmental_grade"] += 1
        elif env["grade"] == "not-applicable":
            coverage["environmental_not_applicable"] += 1
        coverage["environmental_score"] += env["score"] is not None
        coverage["carbon_reference"] += env["carbon"]["status"] != "unavailable"
        coverage["water_reference"] += env["water"]["status"] != "unavailable"
        if nutrition["nutriscore_grade"] in ["A", "B", "C", "D", "E"]:
            coverage["nutriscore_grade"] += 1
        elif nutrition.get("nutriscore_status") == "not_applicable":
            coverage["nutriscore_not_applicable"] += 1
        coverage["nutrition_facts"] += any(
            n["per_100g"] is not None or n["per_serving"] is not None
            for n in nutrition["nutriments"].values()
        )
        coverage["packaging"] += prod["packaging"] != "Not available"
        coverage["ingredients"] += prod["ingredients_text"] != "Not available"
        coverage["quantity"] += bool(prod["quantity"])
        coverage["retrieved_timestamp"] += bool(prod.get("registry_retrieved_at"))
    print(json.dumps(coverage, indent=2))


if __name__ == "__main__":
    main()
