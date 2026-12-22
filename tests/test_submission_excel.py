from io import BytesIO

import pytest
from openpyxl import Workbook

from core.exceptions import AppException
from services.submission_excel import parse_submission_excel


def workbook(*rows):
    book = Workbook()
    book.active.append(["student_id", "score"])
    for row in rows:
        book.active.append(row)
    data = BytesIO()
    book.save(data)
    data.seek(0)
    return data


def test_preserves_source_rows_and_accepts_zero_score():
    valid, errors = parse_submission_excel(workbook([11, 0], [12, -1], [13, 2.5]), 4)
    assert [(number, row.student_id) for number, row in valid] == [(2, 11), (4, 13)]
    assert valid[0][1].score == 0
    assert errors == [{"row": 3, "reason": "INVALID_ROW"}]


def test_rejects_formula_before_recording_any_rows():
    with pytest.raises(AppException):
        parse_submission_excel(workbook([11, 10], [12, "=1+1"]), 4)
