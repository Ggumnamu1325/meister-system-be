import pytest

from core.exceptions import AppException, ErrorCode
from services.thresholds import evaluate_grade


@pytest.mark.security
@pytest.mark.parametrize("grade", [None, 0, 4, True, "2"])
async def test_invalid_grade_is_rejected(grade):
    with pytest.raises(AppException) as exc:
        await evaluate_grade(None, 2026, grade, [], [], [])
    assert exc.value.error_code == ErrorCode.VALIDATION_ERROR
