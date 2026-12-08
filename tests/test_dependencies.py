"""Tests for FastAPI dependency injection providers and dependency overrides."""

from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from main import app
from dependencies import get_db_session, get_f1_data, get_cloud_llm_service
from cloud_llm import CloudLLMService


def test_get_db_session_yields_session():
    """Verify get_db_session yields an active Session and cleans up on exit."""
    gen = get_db_session()
    db = next(gen)
    assert isinstance(db, Session)
    # Closing generator cleans up
    with pytest.raises(StopIteration):
        next(gen)


@pytest.mark.needs_data
def test_get_f1_data_returns_datasets():
    """Verify get_f1_data returns 6 cached DataFrames."""
    data = get_f1_data()
    assert isinstance(data, tuple)
    assert len(data) == 6
    results, races, drivers, seasons, constructors, driver_standings = data
    assert not races.empty
    assert not drivers.empty


def test_get_cloud_llm_service_instance():
    """Verify get_cloud_llm_service provides a CloudLLMService instance."""
    service = get_cloud_llm_service()
    assert isinstance(service, CloudLLMService)


def test_dependency_override_in_fastapi():
    """Verify FastAPI's dependency_overrides works seamlessly with our DI providers."""
    mock_service = MagicMock(spec=CloudLLMService)
    mock_service.test_connection.return_value = {
        "active_provider": "mock-llm",
        "model": "mock-model-v1",
        "available": True,
        "latency_seconds": 0.001,
        "error": None,
        "configured_keys": {}
    }

    app.dependency_overrides[get_cloud_llm_service] = lambda: mock_service
    client = TestClient(app)

    try:
        response = client.get("/api/llm/status")
        assert response.status_code == 200
        payload = response.json()
        assert payload["active_provider"] == "mock-llm"
        assert payload["model"] == "mock-model-v1"
        mock_service.test_connection.assert_called_once()
    finally:
        app.dependency_overrides.clear()
