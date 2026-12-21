from unittest.mock import AsyncMock, MagicMock

from services import teacher_class_students as service


async def test_filter_applies_before_pagination(monkeypatch):
    conn, cur = MagicMock(), AsyncMock()
    conn.cursor.return_value.__aenter__.return_value = cur
    cur.fetchall.return_value = [{"student_id": i} for i in (1, 2, 3)]
    annual = {"total_score": 100, "pending_count": 0, "net_point_total": 0, "volunteer_hours": 0}
    monkeypatch.setattr(service, "load_annual_status", AsyncMock(side_effect=[
        {**annual, "cert_status": "미달성"}, {**annual, "cert_status": "달성"}, {**annual, "cert_status": "달성"},
    ]))
    rows, metadata = await service.list_class_students(
        conn, {"year": 2026, "year_id": 1}, {"grade": 2, "class_no": 1}, "달성", None, 2, 1,
    )
    assert [row["student_id"] for row in rows] == [3]
    assert metadata.total_elements == 2
