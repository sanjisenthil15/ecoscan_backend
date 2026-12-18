"""Audit the current seed plus persisted enrichment, using a local-only path."""
import json
from app.services.product_retrieval_service import ProductRetrievalService


def main():
    all_products = ProductRetrievalService._load_all_datasets()
    coverage = dict(products=len(all_products), environmental_grade=0, environmental_score=0,
                    carbon_reference=0, water_reference=0, nutriscore_grade=0, nutrition_facts=0)
    for barcode in all_products:
        record = ProductRetrievalService.get_product(barcode)
        env = record["environment"]
        nutrition = record["nutrition"]
        coverage["environmental_grade"] += env["grade"] is not None
        coverage["environmental_score"] += env["score"] is not None
        coverage["carbon_reference"] += env["carbon"]["status"] != "unavailable"
        coverage["water_reference"] += env["water"]["status"] != "unavailable"
        coverage["nutriscore_grade"] += nutrition["nutriscore_grade"] in ["A", "B", "C", "D", "E"]
        coverage["nutrition_facts"] += any(n["per_100g"] is not None or n["per_serving"] is not None
                                           for n in nutrition["nutriments"].values())
    print(json.dumps(coverage, indent=2))


if __name__ == "__main__":
    main()
