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
5. 실행 결과: `RunInfo`(`run.json`), `StepOutput`(`step-<n>.json`), `DocOutput`(`doc-<doc_id>.json`), 폴더 전체는 `mdcontract.layout.load_run_dir`. 선택 파일 `RawResponses`(`raw-<doc_id>.json`, 모델의 원래 응답)는 `mdcontract.layout.load_raw_responses`

`import mdcontract`와 꼴 모듈(`enums`, `_types`, `extraction`, `semantic`, `world`, `case`, `reconcile_result`, `run`, `schema_lint`)은 파일, 시계, 난수, 네트워크, 프로세스 모듈을 불러오지 않는다. 불러오는 것은 `pydantic`과 표준 모듈 몇 개(`__future__`, `abc`, `collections`, `dataclasses`, `datetime`(형으로만), `decimal`, `enum`, `fractions`, `functools`, `hashlib`, `itertools`, `json`, `math`, `operator`, `re`, `typing`, `typing_extensions`, `unicodedata`)뿐이다(`contract/tests/test_import_closure.py`가 소스의 import를 전이로 걸어 본다). 파일을 다루는 것은 `mdcontract.layout`(입력 배치와 `load_run_dir`)과 `mdcontract.schemas`(JSON Schema 쓰기)이고, 따로 불러올 때만 들어온다.

두 명령(`mda extract-batch`, `mda run-case`)의 입력 파일 배치는 `mdcontract.layout`이 정한다: 사례 입력 폴더(`case_input.yaml`, `docs/<doc_id>/p<n>.png`), 일괄 읽기 폴더(`<doc_id>/p<n>.png`), `--oracle` 폴더(`<doc_id>.json`), `--config` 파일(JSON 객체 하나, `RunInfo.config`와 같은 내용).

## `mda` 명령 규약

두 명령(`extract-batch`, `run-case`)에 같다. 지시서와 두 저장소의 문서에 따로 있던 규약을 여기와 `mdcontract/layout.py`의 머리말(영어로 같은 내용)에 적는다. `RULES.md` 5.2절의 "못 박음(2026-11-24~25)"이 이 자리를 가리킨다.

- 종료 코드 0은 `--out` 폴더가 완성되어 `mdcontract.layout.load_run_dir`로 읽힌다는 뜻이다
- `--out`은 없는 경로여야 한다. 무엇이든 있으면 종료 2이고 아무것도 쓰지 않는다(사용자 결정 2026-11-24)
- 재생·가짜 구성은 앱 전용 환경 변수 없이 돈다. 외부 제공사를 부르는 구성은 부모 환경에서 둘을 받는다: 비용 장부의 자리 `MDA_COST_LEDGER`(절대 경로)와 제공사의 키 `ANTHROPIC_API_KEY`. 둘 다 구성 파일에 넣지 않는다(구성 내용은 `run.json`에 남는다). 외부 구성인데 하나라도 없으면 제공사를 부르지 않고 실패한다. 측정 명령은 부모의 환경을 그대로 넘기고 아무것도 더하지 않는다 (K51)
- 구성 파일은 풀이하지 않고 그대로 넘긴다
- git 밖에서는 `app_commit`이 `unknown`이다

> 덧붙인 안내(규약 아님). 그 밖의 0이 아닌 종료 코드(앱이 아직 만들지 않은 명령에 쓰는 "구현 안 됨" 3 등)에는 계약이 뜻을 정하지 않는다. 측정 명령에는 0이 아니면 모두 명령 실패이고 출력 폴더를 믿지 않는다(`RULINGS.md` K44의 채점 보류).

## 원래 응답 파일

실행 결과 폴더(`extract-batch`와 `run-case` 둘 다)에 선택 파일 `raw-<doc_id>.json`(`RawResponses`)을 둘 수 있다. 문서마다 많아야 하나이고, 그 실행의 문서(`doc-*.json`의 문서나 걸음의 문서)만 된다. `mdcontract.layout.load_run_dir`는 이 파일을 열지 않고 이름의 꼴과 그 문서가 실행에 있는지만 본다(`RunOutput`에 원래 응답 칸은 없다). 내용의 꼴은 `mdcontract.layout.load_raw_responses`가 본다. 꼴:

- `doc`: 문서 ID
- `attempts`: 그 문서를 읽느라 부른 호출의 목록(다시 묻기와 다시 시도 포함, 순서대로). 항목마다 `outcome`(성공이면 `success`, 실패면 그 호출의 `Failure.kind` 값)과 `body`(제공사가 돌려준 본문. 아무 JSON 값. 본문이 없으면 null)

이 꼴은 요청의 머리글, 키, 요청 본문을 담지 않는다. 그것들을 넣지 않는 것은 앱의 몫이고 계약은 꼴만 본다. 평가기는 이 파일을 열지 않는다(`load_raw_responses`를 부르지 않는다. `load_run_dir`는 이름만 보고 파일을 조회하지도 않는다). 그래서 있든 없든, 읽을 수 없거나 사라졌거나 꼴이 깨졌든 채점 결과가 같다. 측정 명령은 원래 응답의 꼴을 보지 않는다(앱의 몫). 예시는 `examples/example_run_extract_batch/raw-*.json`.

검사 함수

| 함수 | 보는 것 |
|---|---|
| `semantic_errors` | 추출 결과의 뜻 검사 넷(FIELDS.md 5.1, K23) |
| `line_id_errors` | 줄 ID가 쪽과 순서에서 다시 매긴 것과 같은가(저장하는 꼴이 받을 때도 본다) |
| `uniqueness_errors` | 세계의 유일성(K29. 세계를 읽을 때도 본다) |
| `initial_state_errors` | 처음 상태가 세계에 맞는가. 발주번호가 세계와 겹치지 않는가(K30). RULES.md 4장의 세계 불변식을 더한 줄에도: 단위가 그 품목의 기본 단위이거나 환산이 있는가, 단가표 기간이 같은 거래처·품목의 세계 줄과 처음 상태의 다른 줄과 겹치지 않는가. 계약 PR(2026-11-25)에서 더한 검사: 거래처와 품목이 세계에 있는가, 발주의 거래처는 협력사이고 단가표의 거래처는 고객인가 |
| `expected_case_errors` | `expected.yaml`과 `case.yaml`의 걸음이 맞는가: 사례의 걸음마다 기대가 하나씩 있는가(F9), approve의 결과가 걸음의 사유와 기대한 요약에 맞는가(F8), approve 걸음의 기대가 conflict가 아닌가(K27, `approve_step_conflict`) |
| `is_blank_reason` | 사유가 비었는가: 빈 글자이거나 유니코드 White_Space 글자(`WHITE_SPACE`)뿐인가(K36, K50). 사유의 꼴 `NonBlankText`가 같은 글자 집합으로 거절한다 |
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

JSON Schema의 `pattern`은 끝의 `$`를 `$(?![\s\S])`로 적는다(ECMA-262와 Python `jsonschema`의 `re.search` 둘 다에서 글의 진짜 끝만 맞게. `model_output.schema.json`에는 패턴이 없고 고쳐 쓰지 않는다). 패턴은 `\s`, `\d`, `\w` 같은 엔진마다 다른 글자 묶음을 쓰지 않고 공백은 `WHITE_SPACE`를 글자마다 적는다. 내보낸 스키마 패턴은 lookahead를 지원하는 엔진(ECMA-262, Python `re`)을 전제한다. 그 패턴의 발주번호 글자 클래스는 짝 없는 서로게이트(U+D800~U+DFFF)도 거절한다(pydantic이 그런 글을 패턴 전에 거절하므로 맞춘다). 사유(`NonBlankText`)의 패턴은 pydantic에서는 "공백 아닌 글자 하나"를 찾는 한 글자 클래스이고, 내보낸 스키마에서는 글 전체를 보는 꼴(`NON_BLANK_TEXT_PATTERN`: 앞의 공백, 공백 아닌 글자 하나, 나머지. 줄바꿈은 받는다)이다. 짝 없는 서로게이트가 글 어디에 있든 거절해 pydantic과 같은 답을 낸다. ECMA-262는 Unicode 모드(`u` 플래그)를 전제한다. `u` 없이 돌리는 검증기는 보충 평면 글자(U+10000 이상)가 든 발주번호를 거절하고, 그런 글자가 든 사유도 거절한다. Rust `regex`·RE2 기반 검증기에는 `build_schema(..., true_end=False)`의 `$` 판을 쓴다(lookahead와 서로게이트 구간이 없는 pydantic의 패턴 그대로다). JSON Schema는 칸의 꼴만 담는다. 칸 사이의 검사(규칙의 범위, 상태와 대조 결과의 짝, 줄 ID의 일관성, 세계의 유일성, 목록의 순서)는 `mdcontract`의 pydantic 꼴에만 있다. 다른 언어로 계약을 읽을 때는 이 검사들을 따로 옮겨야 한다.

`model_output.schema.json`이 제공사에 보내는 꼴이다. `mdcontract.model_output_violations`로 제약(모든 키 필수, 재귀 없음, 수 범위와 글자 길이 제약 없음, 모든 객체 `additionalProperties: false`)을 검사한다.
