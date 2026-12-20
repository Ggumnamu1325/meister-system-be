# 진급 마이그레이션과 연동 순서

진급 준비는 생활규정 설명과 학년도별 봉사 기준을 같은 트랜잭션에서 복제한다. 이를 위해 #38의 스키마 커밋 `e841a2d`를 먼저 반영했다. #38의 API 구현과 별개로 #34만 적용한 DB에서도 진급 준비를 실행할 수 있다.

| 순서 | 리비전 | 선행 리비전 | 변경 |
| --- | --- | --- | --- |
| 1 | `0003_partc_criteria_imports` (#38) | `0002_years` | 생활규정 설명, 봉사 기준, 중복 반영 방지 테이블 |
| 2 | `0004_promotions` (#34) | `0003_partc_criteria_imports` | 진급 명단 해시, 미리보기 시각, 교사 배정안 |
| 3 | `0005_area_description` (#51 연동안) | `0004_promotions` | 인증 영역 설명 |

#34의 head는 `0004_promotions`다. #51은 #34 반영 후 최신 develop을 기준으로 기존 `0003_area_description`의 파일명과 리비전을 `0005_area_description`으로 바꾸고 선행 리비전을 `0004_promotions`로 지정한다. 기존 파일을 중복으로 남기지 않는다. main.py에서 평가 영역 수정, 기준 복제, 증빙 다운로드, 진급, 봉사 라우터가 각각 한 번씩 등록되는지 확인한다. 병합 전 `alembic heads` 출력은 한 줄이어야 한다.

## 설치 및 검증

- 기존 `0002_years` 또는 `0003_partc_criteria_imports` DB는 백업 후 `alembic upgrade head`를 실행한다.
- 최신 `databases_v2.sql`로 초기화한 빈 DB는 `alembic stamp 0001_baseline_v2` 후 온라인으로 `alembic upgrade head`를 실행한다. 온라인 실행은 기존 컬럼과 테이블을 확인한다.
- `alembic current`와 `alembic heads`의 리비전이 일치하는지 확인한다. 오프라인 SQL 생성은 실제 스키마의 기존 컬럼을 검사할 수 없으므로 이전 버전 스키마에만 사용한다.

## 이전 #34 초안을 적용한 개발 DB

이미 `0003_promotions`를 적용한 개발 DB는 리비전 이름이 변경되어 별도의 전환이 필요하다. 아래 절차는 기존 리비전이 정확히 한 행의 `0003_promotions`이고, `0002_years`가 정상 적용됐으며, `promotion_batches`에 `roster_hash`, `source_hash`, `previewed_at`, `teacher_mappings`가 모두 있는 경우에만 사용한다. 일부 컬럼만 존재하거나 다른 리비전이 있으면 먼저 실제 스키마와 변경 이력을 대조한다.

1. 쓰기를 중지하고 복구 가능한 백업을 만든다. `SELECT version_num FROM alembic_version`과 `SHOW COLUMNS FROM promotion_batches`로 위 전제 조건을 확인한다.
2. 새 코드에서 `alembic stamp --purge 0002_years`로 버전 표지만 다시 기록한다. 이 명령은 기존 버전 기록을 모두 지우므로 다른 이력이 있는 DB에는 실행하지 않는다.
3. `alembic upgrade head`를 실행한다. Part C 스키마를 추가하고 기존 진급 컬럼은 유지한다. 진급 배치 수와 해시 보존 여부를 확인한다. 이전 초안의 downgrade는 진급 데이터를 제거하므로 전환에 사용하지 않는다.
