from fastapi import APIRouter
from app.api.v1.endpoints import (
    auth,
    users,
    products,
    blockchain,
    analytics,
    registration,
    verification,
    transparency,
)

api_router = APIRouter()

# endpoint routers
api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(products.router, prefix="/products", tags=["products"])
api_router.include_router(blockchain.router, prefix="/blockchain", tags=["blockchain"])
api_router.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
api_router.include_router(
    registration.router, prefix="/register", tags=["registration"]
)
api_router.include_router(verification.router, tags=["verification"])
api_router.include_router(transparency.router, tags=["transparency"])
