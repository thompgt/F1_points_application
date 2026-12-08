"""FastAPI dependency injection providers.

This module provides reusable, injectable dependencies for FastAPI routes,
enabling clean separation of concerns, test isolation, and dependency overriding.
"""

from __future__ import annotations

from typing import Generator, Tuple
import pandas as pd
from sqlalchemy.orm import Session

from db import SessionLocal, get_db
import cloud_llm
from cloud_llm import CloudLLMService


def get_db_session() -> Generator[Session, None, None]:
    """Provide a database session per request lifecycle."""
    yield from get_db()


def get_f1_data() -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Provide cached F1 domain datasets (results, races, drivers, seasons, constructors, standings)."""
    import main
    return main.load_data()


def get_constructor_standings() -> pd.DataFrame:
    """Provide the cached constructors' standings (after every round)."""
    import main
    return main.load_constructor_standings()


def get_cloud_llm_service() -> CloudLLMService:
    """Provide the active Cloud / Local LLM analytics service."""
    return cloud_llm.get_cloud_llm()
