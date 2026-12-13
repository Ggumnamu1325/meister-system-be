from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from pydantic import ValidationError

from core.authorization import get_current_user
from core.database import get_db, get_redis
from main import app
from schemas.years import ChangeYear, NewYear
from services import years


@pytest.fixture
async def client(monkeypatch, redis_wrapper):
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: MagicMock())
    monkeypatch.setitem(app.dependency_overrides, get_redis, lambda: redis_wrapper)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.security
@pytest.mark.parametrize("role", ["student", "teacher"])
async def test_admin_only(client, monkeypatch, role):
    actor = SimpleNamespace(role=role, uuid="test")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    assert (await client.post("/api/v2/years", json={"year": 2027})).status_code == 403
    assert (await client.patch("/api/v2/years/2027", json={"status": "ACTIVE"})).status_code == 403


@pytest.mark.security
async def test_year_validation(client, monkeypatch):
    assert (await client.get("/api/v2/years")).status_code == 401
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: SimpleNamespace(role="admin", uuid="test"))
    assert (await client.post("/api/v2/years", json={"year": 2027, "role": "admin"})).status_code == 400
    with pytest.raises(ValidationError):
        ChangeYear(status="ACTIVE", is_activated=False)


@pytest.mark.security
async def test_failed_audit_rolls_back(monkeypatch):
    conn = MagicMock()
    conn.autocommit, conn.commit, conn.rollback = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(years, "write_audit_log", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await years.create_year(conn, SimpleNamespace(role="admin", uuid="test"), NewYear(year=2027))
    conn.rollback.assert_awaited_once()
    conn.commit.assert_not_awaited()
    conn.autocommit.assert_awaited_with(True)
