"""routers/ 패키지 자동 등록 검증 회귀 테스트."""

from __future__ import annotations

from main import app


def test_autoload_registers_all_existing_routes_without_duplicates() -> None:
    """자동 등록 후 기존 43개 엔드포인트가 중복 없이 모두 /api/v2 아래에 등록되는지 검증."""
    paths = app.openapi()["paths"]
    ops = [
        (method.upper(), path)
        for path, methods in paths.items()
        for method in methods
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) == len(set(ops)) == 43

    expected = {
        ("GET", "/health"),
        ("GET", "/health/ready"),
        ("POST", "/api/v2/auth/login"),
        ("GET", "/api/v2/codebook"),
        ("POST", "/api/v2/uploads"),
        ("GET", "/api/v2/years"),
        ("POST", "/api/v2/years/{target_year}/copy-from/{source_year}"),
        ("GET", "/api/v2/criteria/grade-thresholds"),
        ("POST", "/api/v2/submissions/{submission_id}/download-ticket"),
        ("POST", "/api/v2/volunteer/plans"),
        ("POST", "/api/v2/volunteer/records"),
    }
    assert expected.issubset(set(ops))
