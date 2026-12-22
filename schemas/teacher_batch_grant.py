from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator

from schemas.common import StrictBaseModel

StudentId = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


class BatchGrant(StrictBaseModel):
    student_ids: list[StudentId] = Field(min_length=1, max_length=100,
                                         validation_alias=AliasChoices("student_ids", "studentIds"))
    item_id: StudentId = Field(validation_alias=AliasChoices("item_id", "itemId"))
    score: Decimal = Field(ge=0, le=999.99, max_digits=5, decimal_places=2)
    content: str | None = Field(default=None, max_length=200, validation_alias=AliasChoices("content", "detail"))
    activity_date: date | None = Field(default=None, validation_alias=AliasChoices("activity_date", "activityDate"))
    comment: str | None = Field(default=None, max_length=5000)

    @field_validator("student_ids")
    @classmethod
    def unique_students(cls, student_ids):
        if len(set(student_ids)) != len(student_ids):
            raise ValueError("학생 ID 목록에 중복이 있습니다.")
        return student_ids


class BatchGrantFailure(StrictBaseModel):
    student_id: int
    code: str


class BatchGrantView(StrictBaseModel):
    registered_count: int
    failed_count: int
    failed_student_ids: list[int]
    failures: list[BatchGrantFailure]
