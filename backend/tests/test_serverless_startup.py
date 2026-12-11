from unittest.mock import Mock

import pytest

from app import main
from app.core.config import settings


@pytest.mark.asyncio
async def test_serverless_lifespan_verifies_schema_without_mutating_or_recovering(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(main, "is_serverless_runtime", lambda: True)
    verify_schema = Mock()
    monkeypatch.setattr(main, "verify_production_schema", verify_schema)
    synchronize_schema = Mock(side_effect=AssertionError("serverless startup must not mutate schema"))
    monkeypatch.setattr(main, "ensure_production_schema", synchronize_schema)
    monkeypatch.setattr(main, "SessionLocal", Mock(side_effect=AssertionError("startup recovery must be scheduled")))
    monkeypatch.setattr(main, "dispose_engine", Mock())

    app = main.create_app()
    async with main.lifespan(app):
        pass

    verify_schema.assert_called_once_with(main.engine)
    synchronize_schema.assert_not_called()
