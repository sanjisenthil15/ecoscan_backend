"""Run separately from the API: python -m app.scripts.refresh_catalogue --limit 20."""
import argparse
import time
from app.services.product_cache import ProductCache
from app.services.product_retrieval_service import ProductRetrievalService
from app.services.open_food_facts_service import ExternalAPITimeoutException


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--max-age-days", type=int, default=30)
    args = parser.parse_args()
    attempted = updated = failed = 0
    for barcode in ProductRetrievalService._load_all_datasets():
        if attempted >= max(0, args.limit):
            break
        _, last = ProductCache.get(barcode)
        if last and time.time() - last < args.max_age_days * 86400:
            continue
        attempted += 1
        try:
            if ProductRetrievalService.refresh_product(barcode):
                updated += 1
        except ExternalAPITimeoutException:
            failed += 1
        print(f"attempted={attempted} updated={updated} unavailable={failed}", flush=True)
        time.sleep(5)  # at most 12 lookups/minute for each registry in this single worker
    print("Complete. Cached values remain on disk; no missing metrics were invented.")


if __name__ == "__main__":
    main()
