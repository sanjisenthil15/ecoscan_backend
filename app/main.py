from dotenv import load_dotenv; load_dotenv()
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1.endpoints.products import router as product_router
from app.services.product_cache import ProductCache
from app.services.product_retrieval_service import ProductRetrievalService

app = FastAPI(
    title="EcoScan AR Backend",
    description="Backend API for EcoScan AR",
    version="1.0.0"
)

# Enable CORS for Flutter web / Chrome
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(product_router)


@app.get("/")
def root():
    return {
        "message": "Welcome to EcoScan AR Backend!"
    }


@app.get("/health")
def health():
    return {
        "status": "ok"
    }


@app.get("/health/details")
def health_details():
    dataset_count = len(ProductRetrievalService._load_all_datasets())
    try:
        cached_count = ProductCache.count()
        cache_status = "ok"
    except Exception:
        cached_count = 0
        cache_status = "error"
    return {
        "status": "ok",
        "dataset_products": dataset_count,
        "cache_status": cache_status,
        "cached_external_products": cached_count,
    }

if __name__ == "__main__":
    import uvicorn
    import os
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
