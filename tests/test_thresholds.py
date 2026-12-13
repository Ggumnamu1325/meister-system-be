from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError

from core.authorization import get_current_user
from core.database import get_db, get_redis
from main import app
from schemas.thresholds import ThresholdBatch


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
