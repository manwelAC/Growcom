"""
Growcom Central Data API — Single Source of Truth.
Wraps H-pun/growtopia-api (items.dat parser, RTTEX converter, Wiki scraper, and live status).
"""

from contextlib import asynccontextmanager
import hmac
import logging
import os

from fastapi import Depends, FastAPI, Header, HTTPException
from app.api.v1 import converter, items, wiki, world
from app.config import settings
from app.core.items_parser import items_index

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)


def verify_internal_api_key(
    x_internal_api_key: str | None = Header(default=None, alias="X-Internal-API-Key"),
) -> None:
    """Require X-Internal-API-Key on all internal /api/v1/* endpoints."""
    expected = settings.internal_api_key.strip()
    if not expected:
        return
    if not x_internal_api_key or not hmac.compare_digest(x_internal_api_key, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.textures_dir.mkdir(parents=True, exist_ok=True)
    # Load items.dat in a background thread so Uvicorn binds $PORT and answers /api/v1/health
    # within ~1-2 seconds on Render free-tier cold starts (preventing hibernate-wake-error 503s).
    items_index.load_async(settings.items_dat_path)
    yield


# Hide interactive Swagger/OpenAPI docs on public cloud deployments
_is_cloud = bool(os.getenv("PORT", "").strip())

app = FastAPI(
    title="Growcom Central Data API",
    description="Centralized microservice wrapping H-pun/growtopia-api for the Growcom Discord ecosystem.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if _is_cloud else "/docs",
    redoc_url=None if _is_cloud else "/redoc",
    openapi_url=None if _is_cloud else "/openapi.json",
)

_auth_deps = [Depends(verify_internal_api_key)]
app.include_router(items.router, prefix="/api/v1", dependencies=_auth_deps)
app.include_router(wiki.router, prefix="/api/v1", dependencies=_auth_deps)
app.include_router(converter.router, prefix="/api/v1", dependencies=_auth_deps)
app.include_router(world.router, prefix="/api/v1", dependencies=_auth_deps)


@app.api_route("/", methods=["GET", "HEAD"], tags=["system"])
@app.api_route("/api/v1/health", methods=["GET", "HEAD"], tags=["system"])
async def health_check() -> dict:
    return {
        "status": "ok",
        "service": "Growcom Events by Manwel",
        "items_dat_version": items_index.version,
        "items_loaded": len(items_index.items_by_id),
        "items_loading": items_index.is_loading,
        "using_fallback_catalog": items_index.using_fallback,
    }
