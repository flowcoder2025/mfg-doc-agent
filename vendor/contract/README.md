# mdcontract

제조 문서 처리 에이전트 벤치마크의 계약이다. 묶음 저장소의 이 폴더가 정본이고, 앱 저장소는 폴더 전체를 사본으로 가져가 경로 의존성으로 설치한다. 의존성은 pydantic 하나다.

| 자리 | 내용 |
|---|---|
| `mdcontract/` | 꼴 다섯(pydantic)과 뜻 검사, 모델 출력 스키마 검사 |
| `schemas/` | `mdcontract`에서 뽑은 JSON Schema |
| `FIELDS.md` | 추출 결과의 꼴과 항목의 뜻 |
| `RULES.md` | 값 다듬기, 검산, 대조, 요약, 승인의 규칙 |
| `examples/` | 손으로 쓴 예시(`index.json`이 목록)와 손으로 푸는 사례(`review_cases.md`) |

꼴 다섯

1. 추출 결과: `ExtractionResult`(저장하는 꼴, 겹 2), `ModelExtraction`(모델이 내는 꼴). `to_stored`가 줄 ID를 매기고, `semantic_errors`가 뜻 검사 넷을 한다
2. 세계: `WorldFile`
3. 사례와 세 겹 정답: `Case`(`case.yaml`), `CaseInput`(`case_input.yaml`), `SourceRecord`(`source.yaml`, 겹 1), `ExtractionResult`(`visible.yaml`, 겹 2), `Expected`(`expected.yaml`, 겹 3), `Manifest`(`manifest.json`)
4. 대조 결과: `ReconcileResult`
5. 실행 결과: `RunInfo`(`run.json`), `StepOutput`(`step-<n>.json`), `DocOutput`(`doc-<doc_id>.json`), 폴더 전체는 `mdcontract.layout.load_run_dir`

`import mdcontract`와 꼴 모듈(`enums`, `_types`, `extraction`, `semantic`, `world`, `case`, `reconcile_result`, `run`, `schema_lint`)은 파일, 시계, 난수, 네트워크, 프로세스 모듈을 불러오지 않는다. 불러오는 것은 `pydantic`과 표준 모듈 몇 개(`__future__`, `abc`, `collections`, `dataclasses`, `datetime`(형으로만), `decimal`, `enum`, `fractions`, `functools`, `hashlib`, `itertools`, `json`, `math`, `operator`, `re`, `typing`, `typing_extensions`, `unicodedata`)뿐이다(`contract/tests/test_import_closure.py`가 소스의 import를 전이로 걸어 본다). 파일을 다루는 것은 `mdcontract.layout`(입력 배치와 `load_run_dir`)과 `mdcontract.schemas`(JSON Schema 쓰기)이고, 따로 불러올 때만 들어온다.

두 명령(`mda extract-batch`, `mda run-case`)의 입력 파일 배치는 `mdcontract.layout`이 정한다: 사례 입력 폴더(`case_input.yaml`, `docs/<doc_id>/p<n>.png`), 일괄 읽기 폴더(`<doc_id>/p<n>.png`), `--oracle` 폴더(`<doc_id>.json`), `--config` 파일(JSON 객체 하나, `RunInfo.config`와 같은 내용).

검사 함수

| 함수 | 보는 것 |
|---|---|
| `semantic_errors` | 추출 결과의 뜻 검사 넷(FIELDS.md 5.1, K23) |
| `line_id_errors` | 줄 ID가 쪽과 순서에서 다시 매긴 것과 같은가(저장하는 꼴이 받을 때도 본다) |
| `uniqueness_errors` | 세계의 유일성(K29. 세계를 읽을 때도 본다) |
| `initial_state_errors` | 처음 상태의 발주번호가 세계와 겹치는가(K30) |
| `expected_case_errors` | `expected.yaml`과 `case.yaml`의 걸음이 맞는가: 사례의 걸음마다 기대가 하나씩 있는가(F9), approve의 결과가 걸음의 사유와 기대한 요약에 맞는가(F8) |
| `step_output_problems` | 실행 결과 한 걸음의 상태, 추출 결과나 실패, 대조 결과, 갈래, approve·hold 결과, 승인 걸음의 사유의 짝(K26, K9, K25, F8) |
| `model_output_violations` | 모델이 내는 꼴의 JSON Schema가 제공사 제약을 지키는가(T-CON 2) |

판

- 계약의 판은 `mdcontract.__version__`이고 `pyproject.toml`의 `version`과 같다
- `ExtractionResult.schema_version`("1")은 추출 결과 꼴의 판이고 계약의 판과 다르다

JSON Schema 다시 뽑기(폴더는 늘 인자로 준다)

```sh
python -m mdcontract.schemas write contract/schemas
python -m mdcontract.schemas check contract/schemas
```

JSON Schema는 칸의 꼴만 담는다. 칸 사이의 검사(규칙의 범위, 상태와 대조 결과의 짝, 줄 ID의 일관성, 세계의 유일성, 목록의 순서)는 `mdcontract`의 pydantic 꼴에만 있다. 다른 언어로 계약을 읽을 때는 이 검사들을 따로 옮겨야 한다.

`model_output.schema.json`이 제공사에 보내는 꼴이다. `mdcontract.model_output_violations`로 제약(모든 키 필수, 재귀 없음, 수 범위와 글자 길이 제약 없음, 모든 객체 `additionalProperties: false`)을 검사한다.
