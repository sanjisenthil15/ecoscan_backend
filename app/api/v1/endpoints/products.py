from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from app.services.product_retrieval_service import ProductRetrievalService
from app.services.open_food_facts_service import ExternalAPITimeoutException
from app.services.gemini_service import build_deterministic_insights, analyze_product_sustainability
from starlette.concurrency import run_in_threadpool

router = APIRouter()


def _error_response(status_code: int, status: str, message: str, barcode: str = "") -> JSONResponse:
    content = {
        "success": False,
        "status": status,
        "message": message,
    }
    if barcode:
        content["barcode"] = barcode
    return JSONResponse(status_code=status_code, content=content)


def _validate_barcode_or_error(barcode: str):
    clean_code = str(barcode or "").strip()
    if not clean_code or not ProductRetrievalService.is_valid_barcode(clean_code):
        return clean_code, _error_response(
            400,
            "invalid_barcode",
            f"Invalid barcode '{clean_code}'. Please provide an 8 to 14 digit numeric GTIN/EAN/UPC barcode.",
            barcode=clean_code,
        )
    if ProductRetrievalService.is_placeholder_barcode(clean_code):
        return clean_code, _error_response(
            404,
            "not_found",
            f"Product with barcode '{clean_code}' was not found in verified database or external registries.",
            barcode=clean_code,
        )
    return clean_code, None


@router.get("/product/{barcode}")
def get_product(barcode: str):
    clean_code, validation_error = _validate_barcode_or_error(barcode)
    if validation_error is not None:
        return validation_error

    try:
        result = ProductRetrievalService.get_product(clean_code)
    except ExternalAPITimeoutException:
        return _error_response(
            504,
            "timeout",
            f"External product registry unavailable for barcode '{clean_code}'. Please try again.",
            barcode=clean_code,
        )
    except Exception as e:
        print(f"[SERVER ERROR] Error fetching product '{clean_code}': {e}")
        return _error_response(
            500,
            "server_error",
            "Internal server error occurred while retrieving product.",
            barcode=clean_code,
        )

    if result is None:
        return _error_response(
            404,
            "not_found",
            f"Product with barcode '{clean_code}' was not found in verified database or external registries.",
            barcode=clean_code,
        )

    product_data = result["product"]
    raw_sustainability = result.get("raw_sustainability", {})

    # Generate contextual insights without inventing facts
    try:
        insights = build_deterministic_insights(product_data, raw_sustainability)
        product_data["ai_explanation"] = insights.get("ai_explanation", "")
        product_data["eco_tip"] = insights.get("eco_tip", "")
        product_data["sustainable_alternative"] = insights.get("sustainable_alternative", "")
        product_data["sustainability_tag"] = insights.get("sustainability_tag", "Verified Product")
        product_data["what_this_means_for_you"] = insights.get("what_this_means_for_you", [])
        product_data["ai_provenance"] = insights.get("provenance", "unavailable")
    except Exception as e:
        print(f"[INSIGHTS ERROR] In product endpoint: {e}")
        product_data["ai_explanation"] = "Insights unavailable."
        product_data["eco_tip"] = ""
        product_data["sustainable_alternative"] = ""
        product_data["sustainability_tag"] = "Verified Product"
        product_data["what_this_means_for_you"] = []
        product_data["ai_provenance"] = "unavailable"

    return {
        "success": True,
        "status": "success",
        "barcode": clean_code,
        "source": result["source"],
        "product": product_data,
        "environment": result.get("environment"),
        "nutrition": result.get("nutrition"),
        "ingredients": result.get("ingredients"),
        "packaging": result.get("packaging"),
        "provenance": result.get("provenance")
    }


@router.get("/products/featured")
def get_featured_products(limit: int = Query(10, ge=1, le=50)):
    products = ProductRetrievalService.get_featured_products(limit=limit)
    return {
        "success": True,
        "status": "success",
        "count": len(products),
        "products": products
    }


@router.get("/product/{barcode}/insights")
async def get_optional_insights(barcode: str):
    """Optional contextual AI; never blocks the initial product scan or modifies metrics."""
    clean_code, validation_error = _validate_barcode_or_error(barcode)
    if validation_error is not None:
        return validation_error
    try:
        result = await run_in_threadpool(ProductRetrievalService.get_product, clean_code)
    except ExternalAPITimeoutException:
        return _error_response(
            504,
            "registry_unavailable",
            f"External product registry unavailable for barcode '{clean_code}'. Please try again.",
            barcode=clean_code,
        )
    except Exception as e:
        print(f"[SERVER ERROR] Error fetching insights for '{clean_code}': {e}")
        return _error_response(
            500,
            "server_error",
            "Internal server error occurred while generating insights.",
            barcode=clean_code,
        )
    if not result:
        return _error_response(
            404,
            "not_found",
            f"Product with barcode '{clean_code}' was not found in verified database or external registries.",
            barcode=clean_code,
        )
    insights = await analyze_product_sustainability(result["product"], result["raw_sustainability"])
    return {"success": True, "status": "success", "barcode": clean_code, "insights": insights}
