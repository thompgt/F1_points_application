"""FastAPI API Routers for F1 Points Application."""

from routers.pages import router as pages_router
from routers.standings import router as standings_router
from routers.head_to_head import router as head_to_head_router
from routers.races import router as races_router
from routers.simulation import router as simulation_router
from routers.chat import router as chat_router
from routers.drivers import router as drivers_router
from routers.constructors import router as constructors_router
from routers.race_ml import router as race_ml_router
from routers.export import router as export_router

__all__ = [
    "pages_router",
    "standings_router",
    "head_to_head_router",
    "races_router",
    "simulation_router",
    "chat_router",
    "drivers_router",
    "constructors_router",
    "race_ml_router",
    "export_router",
]
