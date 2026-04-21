"""API v1 endpoints package"""
from api.v1.auth import router as auth_router
from api.v1.users import router as users_router
from api.v1.search import router as search_router
from api.v1.plans import router as plans_router
from api.v1.files import router as files_router
from api.v1.file_groups import router as file_groups_router
from api.v1.field_mappings import router as field_mappings_router
from api.v1.parsing_queue import router as parsing_queue_router
from api.v1.chunked_upload import router as chunked_upload_router
from api.v1.internal import router as internal_router
from api.v1.cascade_search import router as cascade_search_router
from api.v1.payments import router as payments_router
from api.v1.telegram import router as telegram_router
from api.v1.corrections import router as corrections_router
from api.v1.complaints import router as complaints_router
from api.v1.appeals import router as appeals_router
from api.v1.news import router as news_router
from api.v1.server_files import router as server_files_router
from api.v1.datasets import router as datasets_router
from api.v1.snapshots import router as snapshots_router
from api.v1.person import router as person_router
from api.v1.vehicle_search import router as vehicle_search_router
from api.v1.allowed_target_fields import router as allowed_target_fields_router

__all__ = [
    "auth_router",
    "users_router",
    "search_router",
    "plans_router",
    "files_router",
    "file_groups_router",
    "field_mappings_router",
    "parsing_queue_router",
    "chunked_upload_router",
    "internal_router",
    "cascade_search_router",
    "payments_router",
    "telegram_router",
    "corrections_router",
    "complaints_router",
    "appeals_router",
    "news_router",
    "server_files_router",
    "datasets_router",
    "snapshots_router",
    "person_router",
    "vehicle_search_router",
    "allowed_target_fields_router",
]
