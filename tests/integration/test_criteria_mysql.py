"""Run against a local socket and a disposable criteria_test schema loaded from databases_v2.sql."""

import os
from types import SimpleNamespace

import asyncmy
import httpx
import pytest

from core.authorization import get_current_user
from core.database import get_db
from main import app
from services.criteria import evaluate_grade


@pytest.mark.integration
async def test_year_to_grade(monkeypatch):
    socket = os.environ.get("CRITERIA_TEST_SOCKET")
    if not socket:
        pytest.skip("requires isolated MySQL socket")
    conn = await asyncmy.connect(
        unix_socket=socket, user="root", db="criteria_test", autocommit=True, charset="utf8mb4"
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) FROM academic_years")
            assert (await cur.fetchone())[0] == 0, "Use an empty test schema"
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: conn)
        monkeypatch.setitem(
            app.dependency_overrides, get_current_user, lambda: SimpleNamespace(role="admin", uuid="test")
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v2/") as c:
            assert (await c.post("years", json={"year": 2026, "status": "ACTIVE"})).status_code == 201
            assert (await c.post("years", json={"year": 2027, "status": "ACTIVE"})).status_code == 409
            assert (await c.post("years", json={"year": 2027})).status_code == 201
            assert (await c.get("years")).json()["data"][0]["year"] == 2027
            path = "criteria/grade-thresholds"
            rows = (await c.get(path + "?grade=2")).json()["data"]
            assert len(rows) == 5
            aid = rows[0]["area_id"]
            async with conn.cursor() as cur:
                await cur.execute(
                    """INSERT INTO evaluation_items(area_id,name,scoring_type,rule_config,is_temporary)
                    VALUES (%s,'regular',1,JSON_OBJECT('type','FIXED'),0),(%s,'temp',1,NULL,1)""",
                    (aid, aid),
                )
            area = {"area_id": aid, "name": rows[0]["area_name"], "max_score": 90}
            score = {"area_id": aid, "item_id": 1, "status_code": 3, "granted_score": 72}

            async def result():
                return (await evaluate_grade(conn, 2026, 2, [area], [score], []))["areas"][0]["grade"]

            assert await result() == "A"
            changed = dict(rows[0], a_threshold_pct=85)
            body = {"year": 2026, "thresholds": [changed, dict(changed, area_id=99999)]}
            assert (await c.put(path, json=body)).status_code == 400
            assert await result() == "A"
            body["thresholds"] = [changed]
            assert (await c.put(path, json=body)).status_code == 200
            assert await result() == "B"
            copy = "years/2027/copy-from/2026"
            counts = (await c.post(copy)).json()["data"]
            assert counts["copied_items_count"] == 1 and counts["copied_thresholds_count"] == 20
            async with conn.cursor() as cur:
                await cur.execute("""SELECT JSON_UNQUOTE(JSON_EXTRACT(i.rule_config,'$.type'))
                    FROM evaluation_items i JOIN certification_areas a ON i.area_id=a.area_id
                    JOIN academic_years y ON y.year_id=a.year_id WHERE y.year=2027""")
                assert list(await cur.fetchall()) == [("FIXED",)]
            assert "actor_uuid" not in counts
            assert (await c.post(copy)).status_code == 409
            copied = (await c.get(path + "?year=2027&grade=2")).json()["data"][0]
            assert copied["area_id"] != aid and copied["a_threshold_pct"] == 85
            assert (await c.delete(f"{path}/{aid}?grade=2&year=2026")).status_code == 200
            assert (await c.put(path, json=body)).status_code == 200
            assert (await c.patch("years/2026", json={"status": "CLOSED"})).status_code == 200
            assert (await c.put(path, json=body)).json()["code"] == "INACTIVE_YEAR"
            assert (await c.patch("years/2027", json={"status": "ACTIVE"})).status_code == 200
    finally:
        conn.close()
