from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.ingestion import router as ingestion_router
from app.api.reconciliation import router as reconciliation_router
from app.core.config import get_cached_settings

app = FastAPI(title="PennyTrail API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(get_cached_settings().cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(ingestion_router)
app.include_router(reconciliation_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}
