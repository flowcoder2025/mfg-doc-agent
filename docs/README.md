# docs

## 쓰는 법

- [`DEMO.md`](DEMO.md): 시연이 막혔을 때
- [`WEB.md`](WEB.md): 화면과 CSV, 지키지 않는 것
- [`JOBS.md`](JOBS.md): 올리기, 워커, 설정 파일, `extract-batch`
- [`RUN_CASE.md`](RUN_CASE.md): 기준 데이터 넣기와 `run-case`
- [`guide/GUIDE.md`](guide/GUIDE.md): 현장에서 참고하거나 고쳐 쓰는 방법

## 모델

- [`EXTERNAL.md`](EXTERNAL.md): 외부 모델
- [`local.md`](local.md): 로컬 모델
- [`REPLAY.md`](REPLAY.md): 저장한 응답을 다시 쓰는 방식
- [`cost.md`](cost.md): 비용 기록과 지금까지 쓴 돈
- [`extract_tuning.md`](extract_tuning.md): 외부 모델의 설정을 고른 과정
- [`spike.md`](spike.md): 처음에 해 본 작은 실험

## 판정과 승인

- [`RECONCILE.md`](RECONCILE.md): 발주, 단가표와 비교하는 함수
- [`LEDGER.md`](LEDGER.md): 승인, 보류, 수량 배분 기록
- [`RULES.md`](../vendor/contract/RULES.md): 규칙의 정의

## 개발

- [`CONVENTIONS.md`](CONVENTIONS.md): 코드 규칙
- [`CHECKS.md`](CHECKS.md): 구조 검사
- [`CI.md`](CI.md): CI
- [`STACK.md`](STACK.md): 고정한 버전
- [`CONTRACT_SYNC.md`](CONTRACT_SYNC.md): mfg-doc-bench의 계약을 받아 오는 방법
- 현장 가이드(`guide/`)의 글을 고칠 때: `tools/field_guide/content.yaml`을 고치고 `uv run python -m tools.field_guide`를 실행합니다

## 주석과 기록에 나오는 말

- "주 세션", "coordinating session", "the maintainer", "the measurement side"는 모두 계획, 판정, 측정을 맡은 AI 에이전트 세션입니다.
- "일꾼"은 워커(`manage.py worker`)입니다.
- `plan 5.4` 같은 번호는 이 저장소에 없는 계획 문서의 절 번호입니다.

## 테스트와 라이선스 검사

- 이 저장소의 테스트는 앱을 만든 에이전트가 썼습니다. 발주·단가표 비교 테스트의 기대값 일부는 `vendor/contract/examples/`에서 옮겼습니다.
- `scripts/check_licenses.py`는 설치된 패키지에서 AGPL, GPL, SSPL이 나오면 실패합니다. 자동으로 판정하지 못한 패키지는 라이선스를 직접 읽고 `scripts/license_allowlist.toml`에 버전과 이유를 적어야 통과합니다. 로컬 모델을 설치할 때 받는 SciPy가 그런 경우입니다. 휠에 GCC 런타임 예외가 붙은 GPL 라이브러리가 들어 있습니다([`local.md`](local.md)).
- `tests/fixtures/licenses/`의 세 파일은 이 검사의 테스트에 쓰는 FSF의 GPL, LGPL 원문입니다. 각 파일에 적힌 복제 조건을 따릅니다.
