from fastapi import APIRouter

from app.modules.admin.router import router as admin_router
from app.modules.ai.router import router as ai_router
from app.modules.auth.router import router as auth_router
from app.modules.categories.router import router as categories_router
from app.modules.chat.router import router as chat_router
from app.modules.embeddings.router import router as embeddings_router
from app.modules.listings.router import router as listings_router
from app.modules.locations.router import router as locations_router
from app.modules.media.router import router as media_router
from app.modules.notifications.router import router as notifications_router
from app.modules.promotions.router import router as promotions_router
from app.modules.search.router import router as search_router
from app.modules.stores.router import router as stores_router
from app.modules.users.router import router as users_router
from app.modules.verticals.router import router as verticals_router

api_v1_router = APIRouter()
api_v1_router.include_router(auth_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(locations_router)
api_v1_router.include_router(categories_router)
api_v1_router.include_router(media_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(listings_router)
api_v1_router.include_router(search_router)
api_v1_router.include_router(admin_router)
api_v1_router.include_router(ai_router)
api_v1_router.include_router(chat_router)
api_v1_router.include_router(embeddings_router)
api_v1_router.include_router(promotions_router)
api_v1_router.include_router(stores_router)
api_v1_router.include_router(verticals_router)
