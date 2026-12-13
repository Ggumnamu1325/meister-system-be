from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from pydantic import ValidationError

from core.authorization import get_current_user
from core.database import get_db, get_redis
from main import app
from schemas.criteria import ChangeYear, NewYear, ThresholdBatch
from services import criteria


@pytest.fixture
async def client(monkeypatch, redis_wrapper):
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: MagicMock())
    monkeypatch.setitem(app.dependency_overrides, get_redis, lambda: redis_wrapper)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.security
async def test_year_access(client, monkeypatch):
    assert (await client.get("/api/v2/years")).status_code == 401
    for role in ("student", "teacher", "admin"):
        actor = SimpleNamespace(role=role, uuid="test")
        monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda actor=actor: actor)
        for path, data in [("/years", {"year": 2027, "role": "admin"}), ("/years/2027/copy-from/2026", None)]:
            if role == "admin" and not data:
                continue
            r = await client.post("/api/v2" + path, json=data)
            assert r.status_code == (400 if role == "admin" else 403)
        if role != "admin":
            assert (await client.delete("/api/v2/criteria/grade-thresholds/1?year=2026&grade=1")).status_code == 403
            assert (await client.put("/api/v2/criteria/grade-thresholds", json={})).status_code == 403


def test_threshold_formats():
    rows = [{"area_id": 1, "grade_level": k, "min_score": v} for k, v in zip("SAB", [90, 80, 70])]
    data = {"area_id": 1, "grade": 2, "s_threshold_pct": 90, "a_threshold_pct": 80, "b_threshold_pct": 70}
    assert (
        ThresholdBatch(year=2026, grade=2, thresholds=rows).grouped()
        == ThresholdBatch(year=2026, thresholds=[data]).grouped()
    )
    for bad in (
        rows[:2],
        rows + rows,
        [data, data],
        [dict(data, a_threshold_pct=91)],
        [dict(data, role="admin")],
        [dict(data, b_threshold_pct=-1)],
        [dict(data, grade=3)],
        [dict(data, s_threshold_pct=100.01)],
    ):
        with pytest.raises(ValidationError):
            ThresholdBatch(year=2026, grade=2, thresholds=bad)
    with pytest.raises(ValidationError):
        ChangeYear(status="ACTIVE", is_activated=False)


@pytest.mark.security
async def test_failed_audit_rolls_back(monkeypatch):
    conn = MagicMock()
    conn.autocommit, conn.commit, conn.rollback = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(criteria, "write_audit_log", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await criteria.create_year(conn, SimpleNamespace(role="admin", uuid="test"), NewYear(year=2027))
    conn.rollback.assert_awaited_once()
    conn.commit.assert_not_awaited()
    conn.autocommit.assert_awaited_with(True)
