# RULES.md: 값 다듬기, 검산, 대조, 요약, 승인의 규칙

## 0. 이 문서를 읽는 법 (덧붙인 안내. 규칙 아님)

- 이 문서와 `FIELDS.md`만 보고 어떤 사례든 판정을 손으로 끌어낼 수 있게 썼다
- 판정에 쓰는 글은 둘이다. 하나는 계획에서 바꾸지 않고 옮긴 글이다("계획 ... 그대로"라고 적힌 절). 다른 하나는 절마다 끝에 있는 "못 박음" 불릿이다: "못 박음(WI-001 리뷰)"(K1~K36), "못 박음(2026-11-24~25)"(K37, K39~K43, K50. K50은 `FIELDS.md` 5.1절에도 같은 문구로 있다), "못 박음(2026-12-16)"(K52, K53. 5.6절에만 있다). 못 박음은 옮긴 글이 두 가지로 읽히는 곳을 하나로 정한 주 세션의 해석이고 의뢰인 결정이 아니다. 번호, 내용, 근거 절은 묶음 저장소의 `RULINGS.md`에 있다. 2026-11-24~25에 함께 정한 K38과 K44~K48은 이 문서에 절이 없는 줄 짝짓기, 채점과 측정 보고의 규칙이고, K49는 판정이 아니라 묶음을 만드는 규칙이라 둘 다 `RULINGS.md`에만 있다. K51은 규칙이 아니라 `mda` 명령 규약의 해석이라 `contract/README.md`와 `RULINGS.md`에 있다. 5.2절의 "못 박음(2026-11-24~25)"에는 그 명령 규약의 자리를 가리키는 한 줄이 있다. 옮긴 글은 고치지 않는다
- 이 0장은 찾아보기 위한 안내이고 규칙을 더하지 않는다. 부록 나는 이 문서의 말과 꼴의 키를 잇는다
- 절 번호는 계획의 것을 그대로 쓴다. 글 안의 "5.8절", "4장"처럼 이 문서에 있는 번호는 이 문서의 그 절이다. "5.1절"은 이 문서의 5.1절 발췌와 `FIELDS.md`다. "설계 n장"이나 이 문서에 없는 번호는 근거를 밝힌 말이고 판정에 필요하지 않다
- 표는 위에서부터 보고 먼저 맞는 줄이 결과다(5.6절)
- 꼴(키 이름과 값의 모양)은 `mdcontract`가 정한다. 이 문서의 말과 꼴의 키가 어떻게 이어지는지는 부록 나에 있다

## 1. 고정한 것 (계획 1장의 표에서 세 줄 그대로)

| 항목 | 결정 |
|---|---|
| 수의 계산 | 수량, 단가, 금액은 소수 글자(TEXT)로 저장하고 코드에서 정수와 `Fraction`으로만 계산한다. 부동소수를 쓰지 않는다. 합은 SQL이 아니라 코드에서 낸다 |
| 합성 세계의 숫자 | 통화는 원화 하나. 수량과 단가는 정수(무게·길이 단위는 넓힐 때). 세액은 문서 합계 기준으로 공급가액의 10%, 원 미만 버림 |
| 합성 세계의 이름 | 상호, 주소, 전화는 지어낸 것. 사업자등록번호는 검증 자리가 맞지 않는 번호만 쓴다(실존 번호와 겹치지 않게). 그래서 앱은 검증 자리를 검사하지 않는다 |

## 4. 자료 구조 (계획 4장 그대로. 첫 문단의 구현 안내 한 줄만 뺐다)

기준 데이터(적재 뒤 바뀌지 않는다. 적재는 빈 DB에만 한다. 내용의 해시를 `master_version`으로 남긴다)

| 테이블 | 핵심 열 |
|---|---|
| `Company` | 우리 회사의 사업자등록번호, 상호 |
| `Partner` | biz_no, name, is_customer, is_supplier |
| `Item` | code, name, spec, base_unit |
| `PackConversion` | item, unit, per_base(상자 하나에 기본 단위 몇 개) |
| `UnitAlias` | raw, unit(`개`, `ea`, `PCS`를 `EA`로 등. 표기는 데이터이고 코드에 박지 않는다) |
| `ItemAlias` | partner, partner_code, item |
| `PriceList` | partner, item, unit, unit_price, valid_from, valid_to |
| `PurchaseOrder`, `PurchaseOrderLine` | number, partner, order_date, closed / line_no, item, unit, qty, unit_price, due_date, initial_received_qty |
| `Tolerance` | kind(over·price), partner(없을 수 있음), item(없을 수 있음), pct, abs(둘 중 하나는 없을 수 있음) |

세계가 지키는 불변식(T-GEN 1): 같은 거래처·품목의 단가표 기간은 겹치지 않는다. 발주 줄과 단가표의 단위는 그 품목의 기본 단위이거나 환산이 있다. 거래처의 품번은 우리의 어느 품번과도 글자가 같지 않다. 사업자등록번호의 검증 자리는 전부 틀리다.

문서와 처리

| 테이블 | 핵심 열 | 메모 |
|---|---|---|
| `Document` | seq(올린 순번), sha256, original_name, page_count, flow, status, row_version | status: queued, reading, read_failed, review, not_target, approved, held. 쪽 그림 여러 장으로 올린 문서의 sha256은 쪽 해시를 이은 것의 해시다 |
| `Page` | document, no, image_path, sha256 | 추출기에 들어가는 그림 그대로 |
| `Job` | document, config_id, status(queued·running·succeeded·failed), failure_kind, attempt, provider_host, model_id, request_id, usage | 실패도 줄로 남는다 |
| `Extraction` | document, version, config_id, result_json, raw_response_path | 다시 읽으면 새 판 |
| `FieldEdit` | document, extraction_version, path, value, actor, at | 사람이 고친 값. 덧붙이기만 한다. 같은 path는 마지막 것이 유효하다 |
| `Choice` | document, extraction_version, kind(po·item·po_line·unit·doc_type), target, value, actor, at | 사람이 고른 것. 덧붙이기만 한다. 같은 (kind, target)은 마지막 것이 유효하다. 그 문서에만 적용 |
| `ConfirmedQty` | document, extraction_version, line_id, qty, actor, at | 사람이 넣은 확정 수량. 덧붙이기만 한다 |
| `Allocation` | document, line_id, po_line, qty_base | 승인 배분 기록. `UNIQUE(document, line_id)` |
| `DecisionSnapshot` | document, result_json, digest | 승인이나 보류의 트랜잭션에서 계산한 대조 결과. 승인되거나 보류된 문서는 다시 계산하지 않고 이것을 읽는다 |
| `Event` | ts, actor, document, type, from_status, to_status | 글을 담지 않는다 |
| `EventText` | event, text | 사유 |
| `CostLedger` | ts, job, input_tokens, output_tokens, usd | 외부 구성의 누적 비용 |

- `FieldEdit`, `Choice`, `ConfirmedQty`는 추출 판에 묶인다. 다시 읽어 새 판이 생기면 옛 판의 것은 기록으로 남고 새 판에는 적용되지 않는다. 문서 종류 선택(`doc_type`)만 넘어간다
- `Choice.target`과 `value`의 꼴: po는 target `doc`, value는 발주번호. item은 target이 line_id, value는 우리 품번. po_line은 target이 line_id, value는 `발주번호#줄번호`. unit은 target이 line_id, value는 단위. doc_type은 target `doc`, value는 `delivery_note`나 `purchase_order`
- `FieldEdit.path`의 꼴: `header.<항목>` 또는 `line:<line_id>.<항목>`

트리거(이관의 SQL로 넣는다. 정상 서비스 경로를 지키는 수준이다. DB 파일을 직접 여는 사람을 막는 권한 체계는 아니다)

- `Event`, `Allocation`, `DecisionSnapshot`은 UPDATE와 DELETE가 실패한다
- `Document.status`는 approved나 held에서 다른 값으로 바뀌지 않는다
- 문서가 approved나 held인 동안 그 문서의 `Extraction`, `FieldEdit`, `Choice`, `ConfirmedQty`, `Allocation`에 INSERT, UPDATE, DELETE가 실패한다(승인 트랜잭션은 배분 기록을 먼저 쓰고 상태를 바꾼다)

상태 전이는 아래가 전부다.

| 에서 | 으로 | 누가 |
|---|---|---|
| (올림) | queued | 로그인한 사람 |
| queued | reading | 일꾼 |
| reading | review, not_target, read_failed | 일꾼 |
| read_failed, not_target, review | queued | 사람("다시 읽기". not_target에서는 문서 종류를 골라서) |
| review | approved | 사람(5.8절) |
| review, not_target, read_failed | held | 사람(사유 필수) |

approved와 held는 끝 상태다. 보류를 푸는 길은 첫 판에 없다.

#### 못 박음(WI-001 리뷰)

- K29: 세계의 유일성: `Tolerance`는 (kind, partner, item)마다 한 줄, `UnitAlias.raw`, `PackConversion`의 (item, unit), `ItemAlias`의 (partner, partner_code), `Partner.biz_no`, `Item.code`, 발주번호, 발주 안의 줄 번호. 어기면 적재가 실패한다

## 5. 계약 (5.1, 5.2, 5.9, 5.13절은 계획에서 발췌, 5.4~5.8절은 계획 그대로)

### 5.1 줄 ID와 상태 (계획 5.1절에서 그대로. 나머지는 `FIELDS.md`)

```
Line
  line_id          "p{쪽}-{그 쪽에서 위부터 몇째 Line}"  (둘 다 1부터. 코드가 매긴다)
  page             쪽
```

- 모델이 내는 꼴은 위에서 `line_id`와 `bbox`를 뺀 것이다. 줄은 적힌 순서대로 내고 `page`를 붙인다. `line_id`는 코드가 쪽과 순서로 매긴다. 겹 2의 줄 ID도 같은 방식이다
- 모든 키는 필수다. 해당 없는 값은 null이다. 판정과 채점은 status만 보고, read가 아니면 value를 읽지 않는다
- absent는 "그 칸이나 그 값이 문서에 없다", unreadable은 "자리는 있는데 가려져 읽을 수 없다"다

추출기 규약

```
Extractor.extract(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome
ExtractOptions = (doc_type_hint 또는 없음, max_long_edge)
ExtractOutcome = Success(result, raw_response, usage, provider_meta)
               | Failure(kind, detail, raw_response 또는 없음)
Failure.kind   timeout | malformed | refusal | truncated | provider_error | interrupted
```

- 구성 ID는 다음을 묶은 해시다: 추출기 종류, 제공사와 주소, 모델 ID, 실행기와 판, 가중치의 판과 줄인 방식, 지시문 판, 그림 크기, 생각 깊이 설정, 출력 토큰 상한, 꼴의 판. 하나라도 다르면 다른 구성이다

#### 못 박음(WI-001 리뷰)

- K14, K23, K32: `FIELDS.md` 5.1절의 못 박음에 있다

### 5.2 사례의 걸음 (계획 5.2절에서 그대로)

걸음(steps)

| op | 인자 | 하는 일 |
|---|---|---|
| process | doc | 올리고, 읽고(또는 주어진 추출 결과를 쓰고), 다듬고, 검산하고, 대조한다 |
| choose | doc, kind, target, value | `Choice`를 쓴다 |
| edit | doc, path, value | `FieldEdit`를 쓴다 |
| confirm_qty | doc, line_id, qty | `ConfirmedQty`를 쓴다 |
| approve | doc, reason(없을 수 있음) | 5.8절의 `approve` |
| hold | doc, reason | 5.8절의 `hold` |

겹 3(`expected.yaml`)은 걸음 번호마다 그 걸음 뒤의 것을 적는다: 그 문서의 갈래, 규칙별 결과, 검산 결과, 요약 상태, approve와 hold의 결과(approved, conflict, not_approvable, held), 발주 줄별 남은 수량과 초과 수량.

- 사례의 걸음(무엇을 고르고 어떤 사유로 승인하는지)은 기대 판정을 드러낸다. 그래서 앱 저장소에 두지 않고, 측정할 때 묶음 쪽의 측정 명령이 임시 폴더에 사례 입력(`case_input.yaml`: 무작위로 바꾼 case_id, initial_state, steps만. flow, lineage, variant, txn_group, tags는 넣지 않는다)과 쪽 그림을 만들어 넘긴다

앱의 명령 둘(묶음 저장소의 측정 명령이 프로세스로 부른다)

```
mda extract-batch <문서별 쪽 그림 폴더> --config <구성 파일> --out <폴더>
mda run-case <사례 입력 폴더> --level clean|scan --config <구성 파일> --out <폴더>
             [--oracle <문서별 추출 결과 폴더>] [--oracle-before-last]
```

- `extract-batch`는 DB의 기준 데이터 없이 문서마다 읽기만 하고, 문서마다 추출 결과나 실패(종류 포함)를 실행 결과의 꼴로 낸다. 읽기 채점과 손잡이 조정에 쓴다
- `run-case`는 빈 DB를 새로 만들고, 세계와 그 사례의 처음 상태를 올리고, 걸음을 순서대로 실행한다. 승인과 고르기는 화면이 쓰는 것과 같은 함수를 부른다. DB를 새로 만드는 단위는 (사례, 낡은 정도, 구성, 반복)이다. 깨끗함과 스캔을 같은 DB에 넣지 않는다
- `--oracle`은 모든 문서를 주어진 추출 결과로 처리한다("대조만"). `--oracle-before-last`는 마지막 process 걸음의 문서만 추출기로 읽고 앞 문서는 주어진 추출 결과로 처리한다
- 실행 결과(RunOutput 꼴): 걸음마다 `step-<n>.json`에 걸음, 문서의 상태, 추출 결과나 실패(종류 포함), 대조 결과, approve·hold의 결과, 발주 줄별 남은 수량과 초과 수량. 폴더마다 `run.json`에 구성 ID와 그 내용, 앱의 커밋, 쪽 그림의 해시, 계약의 판

정답의 규칙 가운데 두 줄

- 값을 통째로 가린 칸은 겹 2에서 unreadable이다. 기대 판정은 5.6절의 표를 그대로 따른다: 그 값을 직접 견주는 규칙과 검산은 NA(na), 그 값으로 무엇을 찾는 규칙(R3, R5, R7, S5, S7)은 HUMAN, 그 값과 무관한 규칙과 검산은 원래 답 그대로다
- "같은 파일 다시 올림" 사례의 둘째 문서는 첫 문서와 바이트가 같다. "다시 스캔한 같은 명세서" 사례의 둘째 문서는 내용이 같고 바이트가 다르다: 깨끗함에서는 출력 여백만 몇 픽셀 다른 그림, 스캔에서는 씨앗이 다른 스캔 그림이다

#### 못 박음(WI-001 리뷰)

- K27: `run-case`의 approve와 hold 걸음은 그 걸음 직전에 그 문서를 새로 연 화면의 `row_version`과 digest로 부른다. 그래서 걸음으로는 낡은 화면의 conflict가 나오지 않는다(K25의 상태 conflict는 나온다). 낡은 digest의 거절(G4)은 앱의 시험이 본다
- K28: "다시 읽기"는 걸음이 아니다. not_target 문서에 doc_type을 고르면 갈래는 바뀌지만 상태는 not_target 그대로이고 approve는 not_approvable이다. 묶음은 이런 사례를 쓰지 않는다
- K30: 처음 상태의 발주번호가 세계에 이미 있으면 오류다(덮어쓰지 않는다). 세계와 처음 상태를 함께 받는 검사 함수가 이를 본다
- K9: 5.8절의 못 박음에 있다

#### 못 박음(2026-11-24~25)

- `mda` 명령 규약(종료 코드 0의 뜻, `--out`은 없는 경로, 재생·가짜 구성은 앱 전용 환경 변수 없음, 외부 제공사를 부르는 구성은 부모 환경의 `MDA_COST_LEDGER`(절대 경로)와 `ANTHROPIC_API_KEY`를 받고 둘 다 구성 파일에 넣지 않으며 하나라도 없으면 부르지 않고 실패, 측정 명령은 부모의 환경을 그대로 넘기고 더하지 않음, 구성 파일은 그대로, git 밖의 `app_commit`)은 `contract/README.md`의 "`mda` 명령 규약"과 `mdcontract/layout.py`의 머리말에 있다. 환경 변수 문장은 K51이고 나머지는 K 번호가 없다(`--out`은 사용자 결정 2026-11-24)

### 5.4 값 다듬기 (`normalize.py`)

```
normalize(result: ExtractionResult, edits: list[FieldEdit], unit_aliases) -> NormalizedDoc
```

- 사람이 고친 값이 있으면 그 값을, 없으면 모델의 `value`를 쓴다. 어느 쪽이었는지를 항목마다 남긴다
- 수: NFKC로 바꾸고 앞뒤 공백을 뗀 뒤, 앞의 `₩`·`\`(뒤의 공백 포함)와 뒤의 `원`(앞의 공백 포함)을 떼고, 쉼표는 세 자리 묶음 자리에 있을 때만 뗀다. 그 밖의 꼴(`1.200.000`, `1 200`, `(1,200)`, 음수, 지수 표기, 단위가 붙은 `60 EA`, 정수부가 15자리를 넘는 수)은 "꼴이 맞지 않음"이다. 고쳐서 받아들이지 않는다. 수는 수로 견준다(`12.50`과 `12.5`는 같다)
- 날짜: `YYYY-MM-DD`, `YYYY.MM.DD`, `YYYY/MM/DD`, `YYYY. M. D.`(점 뒤 공백과 끝 점은 있어도 된다), `YYYY년 M월 D일`, `YY.MM.DD`(20YY로)만 받는다. 없는 날짜(2월 30일)는 "꼴이 맞지 않음"이다
- 사업자등록번호: 숫자 10자리만 남긴다. 10자리가 아니면 "꼴이 맞지 않음"
- 단위: `UnitAlias`에 있으면 그 단위, 없으면 모르는 단위
- 품번과 발주번호: 앞뒤 공백만 뗀다. 품번을 대문자로 바꾸고 공백과 하이픈을 없앤 `code_key`는 후보를 찾는 데만 쓴다
- 근거 확인: 모델이 낸 수와 날짜 항목은 `evidence_text`를 같은 규칙으로 다듬은 것이 `value`와 다르면 "근거와 값이 다름"을 붙인다. 사람이 고친 항목은 근거를 보지 않고 꼴만 본다
- 사람이 고친 항목은 모델이 낸 상태와 무관하게 꼴이 맞으면 읽은 값이다(모델이 absent나 unreadable로 낸 항목도 같다. 5.1절의 "read가 아니면 value를 읽지 않는다"는 모델의 출력에 대한 말이다). 다만 모델이 unreadable로 낸 항목은 사람이 고친 뒤에도 "확인 필요"로 남는다. 문서에서 보이지 않는 값을 사람이 채운 것이므로 사유를 받는다
- 납기(due_date)는 규칙에 쓰이지 않는다. 꼴이 맞지 않아도 표시만 하고 아래의 "읽지 못함"에 넣지 않는다
- **"읽지 못함"**은 넷을 함께 이른다: absent, unreadable, 꼴이 맞지 않음, 근거와 값이 다름. 이 가운데 absent를 뺀 셋이 붙은 항목은 화면에서 **"확인 필요"**다. 원래 글자는 지우지 않는다

#### 못 박음(WI-001 리뷰)

- K4: "확인 필요"는 둘이다. 하나, unreadable·꼴이 맞지 않음·근거와 값이 다름이 지금 붙어 있는 항목. 둘, 모델이 unreadable로 냈고 사람이 고쳐 읽은 값이 된 항목. 둘째는 "읽지 못함"이 아니다. 규칙과 검산은 고친 값으로 돈다
- K5: 꼴이 맞지 않음이나 근거와 값이 다름이 붙었던 항목, read였던 항목, absent였던 항목은 사람이 고치면(고친 값의 꼴이 맞으면) "확인 필요"가 아니다. 고친 뒤에도 남는 것은 모델이 unreadable로 낸 항목뿐이다
- K21: NFKC, 앞뒤 공백 떼기, 통화 표시 떼기를 한 뒤 남은 글자가 `([0-9]+|[0-9]{1,3}(,[0-9]{3})+)(\.[0-9]+)?` 전체와 맞아야 수다(숫자는 ASCII의 0~9만이다). `.5`, `1.`, `+1`은 "꼴이 맞지 않음"이다. 앞자리 0은 받는다(수로 견준다). 정수부 자릿수는 쉼표를 뺀 숫자의 수다
- K22: 다듬기는 소수를 수로 받고 규칙은 유리수로 정확히 계산한다. 확정 수량의 처음 값은 다듬은 qty 그대로다. 사람이 넣는 `ConfirmedQty`만 0 이상의 정수다. 0 이상의 정수가 아닌 확정 수량은 입력 검증에서 거절한다(아무것도 쓰지 않는다). 사례의 confirm_qty 걸음은 늘 0 이상의 정수다. 합성 세계의 문서에는 정수만 나온다
- K24: evidence_text와 value를 각각 5.4로 다듬어 수는 수로, 날짜는 날짜로 견준다. value가 다듬어지지 않으면 "꼴이 맞지 않음", value는 다듬어지는데 evidence_text가 다듬어지지 않거나 다르면 "근거와 값이 다름"이다
- K34: 5.7절의 못 박음에 있다

#### 못 박음(2026-11-24~25)

- K40: NFKC로 바꾸고 앞뒤 공백을 뗀 글자가 ASCII 숫자, 하이픈(NFKC 뒤의 U+002D), 공백만으로 되어 있고 숫자가 10개일 때만 받는다. 그 밖의 글자가 하나라도 있으면 꼴이 맞지 않음이다
- K41: 날짜도 수와 같이 NFKC로 바꾸고 앞뒤 공백을 뗀 뒤 여섯 꼴을 본다. 꼴 안의 공백은 5.4절에 적힌 대로다: `YYYY. M. D.`는 점 뒤 공백 하나가 있거나 없고 끝 점이 있거나 없다. `YYYY년 M월 D일`은 년과 월 뒤에 공백 하나씩이다. 나머지 넷에는 공백이 없다. 월과 일은 `-`, `/`, `YYYY.MM.DD`, `YY.MM.DD` 꼴에서 두 자리, 나머지 둘에서 한 자리나 두 자리다
- K42: 5.4절의 "공백"(수, 날짜, 사업자등록번호의 공백, 품번·발주번호·문서 번호의 "앞뒤 공백만 뗀다", `code_key`가 없애는 공백)은 유니코드 White_Space 성질의 글자다(수, 날짜, 사업자등록번호는 NFKC 뒤). 칸 수는 보지 않는다. 다만 날짜 꼴 안의 공백(점 뒤, 년과 월 뒤)은 K41대로 하나다
- K43: 사람이 고친 값이 빈 글자이거나 공백뿐이면 모든 갈래에서 꼴이 맞지 않음이다. 값을 지우는 길은 없다

### 5.5 검산 (`checks.py`)

결과는 통과, 실패, 계산할 수 없음(na) 셋이다. 정확히 같아야 통과다. 허용 폭이 없다.

| 검산 | 범위 | 식 | na가 되는 때 |
|---|---|---|---|
| C1 | 줄 | qty x unit_price = amount | 셋 가운데 하나라도 읽지 못함 |
| C2 | 문서 | 줄 amount의 합 = 대상 | 줄 amount 하나라도 읽지 못함, 또는 대상이 정해지지 않음 |
| C3 | 문서 | tax_amount = floor(supply_amount x 0.1) | 둘 가운데 하나라도 읽지 못함 |
| C4 | 문서 | supply_amount + tax_amount = total_amount | 셋 가운데 하나라도 읽지 못함 |

- C2의 대상: supply_amount를 읽었으면 그것. supply_amount와 tax_amount가 둘 다 absent이고 total_amount를 읽었으면 total_amount(세액 구분이 없는 문서의 합계는 줄 금액의 합이다. 세계의 정책). 그 밖에는 정해지지 않음
- 세액이 적혀 있지 않은 것을 면세로 읽지 않는다. C3와 C4가 na일 뿐이다

양식별로 도는 검산(그 칸들이 적혀 있고 읽히는 문서 기준이다. 값이 가려지거나 검산이 깨진 사례는 위 표를 따른다)

| 계보와 변형 | C1 | C2 | C3 | C4 |
|---|---|---|---|---|
| L1 | 돈다 | 돈다(대상: 공급가액) | 돈다 | 돈다 |
| L2, 합계금액 하나 | 돈다 | 돈다(대상: 합계금액) | na | na |
| L2, 합계 줄 없음 | 돈다 | na | na | na |
| L2, 단가 숨김 | na | 합계가 있으면 돈다 | na | na |
| P1 | 돈다 | 돈다 | 세액이 적힌 변형만 | 세액이 적힌 변형만 |
| P2, 단가 없음 | na | na | na | na |

보류용 계보의 표는 보류 묶음 안에 둔다.

#### 못 박음(WI-001 리뷰)

- K16: 양식별 표는 찾아보기다. 판정은 검산 표의 식과 na 조건으로만 한다. 표에 없는 변형도 같다

### 5.6 대조 규칙 (`reconcile.py`)

```
reconcile(ctx: DocContext, doc: NormalizedDoc, choices: list[Choice], confirmed: list[ConfirmedQty],
          master: MasterSnapshot, rules: RuleConfig, ledger: LedgerView, prior: list[PriorDoc])
          -> ReconcileResult
```

- `ctx`는 이 문서의 seq와 sha256이다. `ledger`는 다음 발주들의 줄별 배분 합이다(대조 결과가 아니라 데이터로 정한다): 다듬은 supplier_biz_no와 번호가 같은 거래처의 발주 전부, 다듬은 po_number와 번호가 같은 발주, po 선택의 value가 가리키는 발주. `prior`는 seq가 이 문서보다 작고 상태가 review, approved, held인 문서들의 sha256, 갈래, 다듬은 거래처 번호·문서 번호·발행일·총액이다. R10이 견주는 "문서 종류"는 갈래다(사람이 고른 종류를 따른다)
- 순수 함수다. 입력의 내용이 같으면 결과의 바이트가 같다. 입력의 판은 개수가 아니라 내용의 해시다. 직렬화는 키를 정렬하고, 수는 소수 글자로, 유리수는 분자와 분모로 적는다
- 승인되거나 보류된 문서는 다시 계산하지 않는다(`DecisionSnapshot`을 읽는다). 자기 배분이 든 장부로 다시 계산하면 판정이 뒤집히기 때문이다
- 규칙의 결과는 다섯이다: 일치(MATCH), 허용 안의 차이(WITHIN), 불일치(MISMATCH), 비교할 수 없음(NA), 사람이 판단(HUMAN). 결과마다 근거가 auto인지 human(사람이 골라서 풀림)인지 붙는다
- 아래 표는 위에서부터 본다. 먼저 맞는 줄이 결과다
- 수량은 품목의 기본 단위로 바꿔 견준다(곱셈이라 정확하다). 기본 단위는 계수 1의 환산이 있는 단위다. 단가는 기본 단위당 단가를 유리수로 견준다
- 발주번호와 품번은 다듬은 글자 그대로 견준다. 거래처는 사업자등록번호로 견준다

사람이 고른 것이 유효한 때(같은 (kind, target)에서는 마지막 선택만 본다. 그것이 유효하지 않으면 고르지 않은 것으로 보고 앞의 선택으로 돌아가지 않는다. 화면에 "무효가 된 선택"으로 보인다)

| kind | 유효한 조건 |
|---|---|
| po | 그 번호의 발주가 있다. R2가 MATCH면 그 발주의 거래처가 R2의 거래처다 |
| item | 그 품번의 품목이 있다 |
| po_line | 지금 R3의 발주에 있는 줄이고 그 줄의 품목이 R5의 품목이다 |
| unit | 그 품목의 기본 단위이거나 환산이 있는 단위다 |
| doc_type | delivery_note나 purchase_order |

갈래(`route`): 사람이 문서 종류를 골랐으면 그것. 아니면 doc_type이 delivery_note면 inbound, purchase_order면 outbound, other면 not_target. not_target이면 아래 규칙을 돌리지 않는다.

입고(거래명세서)

| 규칙 | 범위 | 조건 | 결과 |
|---|---|---|---|
| R1 받는 쪽 | 문서 | buyer_biz_no를 읽지 못함 | NA |
| | | 우리 회사 번호와 같음 | MATCH |
| | | 다름 | MISMATCH |
| R2 거래처 | 문서 | supplier_biz_no를 읽지 못함 | NA |
| | | 협력사로 등록된 번호 | MATCH |
| | | 없거나 협력사가 아님 | MISMATCH |
| R3 발주 찾기 | 문서 | 유효한 po 선택이 있음 | MATCH(human) |
| | | po_number를 읽지 못함 | HUMAN(후보 규칙 가) |
| | | 그 번호의 발주가 없음 | HUMAN(후보 규칙 가) |
| | | 발주가 있고 supplier_biz_no를 읽지 못함 | HUMAN(후보: 그 발주 하나) |
| | | 발주가 있고 그 발주 거래처의 번호가 supplier_biz_no와 다름 | MISMATCH |
| | | 발주가 있고 번호가 같음 | MATCH |
| R4 발주 상태 | 문서 | R3이 MATCH가 아님 | NA |
| | | 마감된 발주 | MISMATCH |
| | | 열려 있음 | MATCH |
| R5 품목 | 줄 | 유효한 item 선택이 있음 | MATCH(human) |
| | | item_code를 읽지 못함 | HUMAN(후보를 낸다) |
| | | 우리 품번과 같음 | MATCH |
| | | R2가 MATCH이고 그 거래처의 대응표에 있음 | MATCH |
| | | 그 밖 | HUMAN(후보를 낸다) |
| R6 줄 잇기 | 줄 | R3이나 R5가 MATCH가 아님 | NA |
| | | 이 줄이 이어질 발주 줄(유효한 po_line 선택, 없으면 그 발주에서 이 품목의 하나뿐인 줄)이 문서의 다른 줄과 같음 | 그 줄들 모두 HUMAN(첫 판에는 푸는 길이 없다. 나뉜 줄) |
| | | 유효한 po_line 선택이 있음 | MATCH(human) |
| | | 그 발주에 이 품목의 줄이 없음 | MISMATCH |
| | | 그 발주에 이 품목의 줄이 둘 이상(합쳐진 줄일 수 있음) | HUMAN(사람이 줄 하나를 고른다) |
| | | 발주 줄이 하나로 정해짐 | MATCH |
| R7 단위 | 줄 | R6이 MATCH가 아님 | NA |
| | | 유효한 unit 선택이 있음 | MATCH(human) |
| | | unit을 읽지 못했거나 모르는 단위 | HUMAN |
| | | 그 품목의 기본 단위로 바꿀 수 있는 단위(발주 줄의 단위와 같으면 그대로, 다르면 환산함으로 표시) | MATCH |
| | | 환산이 없음 | HUMAN |
| R8 수량 | 줄 | R6이나 R7이 MATCH가 아님, 또는 qty를 읽지 못함 | NA |
| | | q = 0 | HUMAN |
| | | q ≤ R | MATCH(q < R이면 부분 납품으로 표시) |
| | | q > R이고 초과분이 허용 안 | WITHIN |
| | | q > R이고 초과분이 허용 밖 | MISMATCH |
| R9 단가 | 줄 | R6이나 R7이 MATCH가 아님, 또는 unit_price를 읽지 못함 | NA |
| | | 기본 단위당 단가가 발주 줄과 같음 | MATCH |
| | | 적용할 허용 폭에 abs가 있는데 qty를 읽지 못함 | NA |
| | | 차이가 허용 안 | WITHIN |
| | | 차이가 허용 밖 | MISMATCH |
| R10 중복 | 문서 | `prior`에 같은 sha256의 문서가 있음 | MISMATCH(같은 파일) |
| | | 거래처 번호, 발행일, 총액 가운데 하나라도 정해지지 않음 | NA |
| | | `prior`에 거래처 번호·문서 종류·발행일·총액이 같고, 문서 번호가 둘 다 읽혔으면 번호도 같은 문서가 있음 | HUMAN(중복 의심) |
| | | 그 밖 | MATCH |

- 남은 수량 R = 발주 수량 - 처음 입고된 수량 - 그 발주 줄의 배분 합(전부 기본 단위). R8은 자르지 않은 R로 계산한다(앞선 초과 승인으로 음수일 수 있다). 초과분 = max(q - R, 0)
- R8의 `detail`: 승인 전 남은 수량 max(R, 0), 남는 수량 max(R - q, 0), 초과분. 전부 q 기준이다(확정 수량 기준이 아니다). 화면에는 0 이상만 보인다
- R8의 수량 q는 명세서에 적힌 수량이다(사람이 추출 값을 고쳤으면 고친 값). 확정 수량이 아니다
- 첫 판의 가정: 문서 하나는 발주 하나를 가리킨다. 문서 줄 하나는 발주 줄 하나에 이어진다
- R3의 후보 규칙 가: supplier_biz_no가 협력사로 등록된 번호면, 그 거래처의 열린 발주 가운데 R5가 MATCH인 품목의 줄이 있고 그 줄의 남은 수량이 0보다 큰 발주. 발주일이 빠른 순, 같으면 번호 순. 그 밖에는 후보가 비어 있다(사람이 발주번호를 직접 넣어 고를 수는 있다)
- R5의 후보: `code_key`가 같은 품목, 그다음 품명과 규격이 글자 그대로 같은 품목. 자동으로 고르지 않는다
- R10의 총액: total_amount를 읽었으면 그것. absent면 supply_amount, 그것도 absent면 줄 amount의 합(전부 읽혔을 때). 가는 길에 absent가 아닌 "읽지 못함"을 만나면 정해지지 않음이다. 거래처 번호는 입고에서 supplier_biz_no, 수주에서 buyer_biz_no다
- 납기와 납품 장소는 규칙이 없다. 뽑아서 보여 주기만 한다

수주(고객 발주서)

| 규칙 | 범위 | 조건 | 결과 |
|---|---|---|---|
| S1 받는 쪽 | 문서 | supplier_biz_no를 읽지 못함 / 우리 번호와 같음 / 다름 | NA / MATCH / MISMATCH |
| S2 거래처 | 문서 | buyer_biz_no를 읽지 못함 / 고객으로 등록됨 / 없거나 고객이 아님 | NA / MATCH / MISMATCH |
| S5 품목 | 줄 | R5와 같다. 대응표는 S2가 MATCH일 때 그 고객의 것 | |
| S7 단위 | 줄 | S5가 MATCH가 아님 | NA |
| | | 유효한 unit 선택이 있음 | MATCH(human) |
| | | unit을 읽지 못했거나 모르는 단위 | HUMAN |
| | | 그 품목의 기본 단위로 바꿀 수 있는 단위 | MATCH |
| | | 환산이 없음 | HUMAN |
| S9 단가 | 줄 | S2나 S5나 S7이 MATCH가 아님, 또는 issue_date나 unit_price를 읽지 못함 | NA |
| | | 발주일에 적용되는 그 고객·품목의 단가표 줄이 없음 | HUMAN |
| | | 기본 단위당 단가가 단가표와 같음 | MATCH |
| | | 적용할 허용 폭에 abs가 있는데 qty를 읽지 못함 | NA |
| | | 차이가 허용 안 / 허용 밖 | WITHIN / MISMATCH |
| S10 중복 | 문서 | R10과 같다 | |

- 단가표의 기간은 양 끝 날짜를 포함한다. 견주는 날짜는 발주서의 issue_date다
- 수주에는 수량 규칙, 확정 수량, 배분 기록이 없다

허용 폭

- 종류는 둘이다: 초과 납품(over), 단가 차이(price). 적용할 줄은 (거래처와 품목) → 거래처 → 품목 → 기본값의 순서로 처음 있는 것 하나다. 섞지 않는다. 여기서 거래처는 R2(수주는 S2)가 MATCH일 때의 거래처다. MATCH가 아니면 거래처가 든 줄을 건너뛴다
- over: 비율의 기준은 발주 수량이다. `초과분 ≤ 발주 수량 x pct / 100`이고 `초과분 ≤ abs`이면 허용 안이다(정해진 것만 본다. 둘 다 있으면 둘 다 넘지 않아야 한다). over의 abs는 기본 단위 수량이다
- price: 차이 = |문서 단가 - 기준 단가|(기본 단위당). `차이 ≤ 기준 단가 x pct / 100`이고 `차이 x (기본 단위로 바꾼 q) ≤ abs`이면 허용 안이다. price의 abs는 원이다
- 경계는 포함한다(같으면 허용 안). 차이가 0이면 WITHIN이 아니라 MATCH다
- 적용할 줄이 없을 때의 기본값은 over와 price 각각 pct 0이고 abs는 없다. 세계에 든 숫자는 설명용이고 관행 수치가 아니다

#### 못 박음(WI-001 리뷰)

- K2: pct가 곱해지는 발주 수량은 기본 단위로 바꾼 수량이다(BOX 10, 12개들이면 120)
- K3: 선택이 유효한지는 대조를 계산할 때마다 지금의 입력으로 본다. 앞서 무효였던 마지막 선택도 조건이 다시 맞으면 유효하다. 같은 (kind, target)의 앞선 선택으로 돌아가지는 않는다. T-REC 9의 "처음의 발주 줄 선택은 살아나지 않는다"는 사이에 다른 발주 줄 선택이 놓인 경우를 말한다
- K6: R2가 MATCH가 아니면(NA, MISMATCH) po 선택의 거래처 조건은 보지 않는다. 그 번호의 발주가 있으면 유효하다
- K7: 허용 폭과 대응표의 거래처는 R2(수주는 S2)로만 정한다. po 선택으로 R3이 풀려도 같다
- K10: 거래처 번호와 발행일은 그 항목이 "읽지 못함"(absent 포함)이면 정해지지 않음이다. 등록 여부와 po 선택은 보지 않는다. 문서 번호는 앞뒤 공백만 뗀 글자 그대로 견준다
- K11: R8이 NA면 detail의 셋(승인 전 남은 수량, 남는 수량, 초과분)은 null이다. 그 줄의 승인 전 남은 수량은 `links.remaining_before`로 본다
- K13: basis가 human인 것은 표에 MATCH(human)이라고 적힌 줄에서 떨어진 결과뿐이다. 고친 값으로 나온 결과, 다른 규칙의 선택에 기댄 결과, NA, HUMAN은 auto다
- K17: 같은 파일인지는 `prior` 안에서만 본다. 앞 문서가 read_failed, not_target, queued, reading이면 sha256이 같아도 첫 줄에 맞지 않는다. 보류된 문서는 읽기 실패나 대상 아님에서 보류됐어도 `prior`에 든다. 그런 문서는 sha256만 있고 갈래, 거래처 번호, 문서 번호, 발행일, 총액은 정해지지 않은 것으로 본다(R10의 셋째 줄에는 맞지 않는다)
- K18: R9와 S9의 q는 다듬은 qty(문서에 적힌 수량)다. 확정 수량을 넣어도 "abs가 있는데 qty를 읽지 못함" 줄은 그대로 NA다
- K19: unit 선택이 유효하면 R8, R9, 규칙 S9, `links`, 수주의 qty_base의 환산은 고른 단위로 한다. 확정 수량의 단위는 그 줄의 지금 유효한 단위다(유효한 unit 선택, 없으면 다듬은 unit. 사람이 고친 값 포함). 단위 선택이 바뀌면 같은 수를 새 단위로 다시 읽는다(무효로 만들지 않는다)
- K20: 유효한 doc_type 선택이 있으면 그 값, 없으면 추출 결과의 doc_type으로 정한다. delivery_note는 inbound, purchase_order는 outbound, other는 not_target
- K15: 5.8절의 못 박음에 있다

#### 못 박음(2026-11-24~25)

- K37: 넷째 단계 "기본값"은 partner와 item이 둘 다 null인 줄이다. 그 종류에 그런 줄이 없으면 pct 0, abs 없음을 쓴다. T-GEN 1의 "네 단계가 각각 하나 이상"은 이 줄까지 센다. 세계는 over에만 기본값 줄을 두고 price에는 두지 않아 둘 다 쓰이게 한다(2026-11-24 주 세션, WI-003 지시)
- K39: 발주 줄의 `initial_received_qty`는 그 줄의 `unit`으로 적은 수량이다(`qty`와 같은 단위). 계산할 때 그 줄의 환산으로 기본 단위로 바꾼다. `PoLineState`와 `Allocation.qty_base`는 기본 단위다

#### 못 박음(2026-12-16)

- K52: R10·S10의 총액에서 total_amount와 supply_amount가 absent이면 줄 amount의 합을 쓰되, 그 합은 모든 줄의 amount가 읽혔을 때만 총액이다. absent인 줄 amount가 하나라도 있으면(전부 absent 포함) 총액은 정해지지 않음이다(표의 둘째 줄 "정해지지 않음"에 든다. 첫 줄의 같은 파일은 그보다 먼저 본다). R10 총액 불릿의 "가는 길에 absent가 아닌 '읽지 못함'을 만나면 정해지지 않음"은 total_amount와 supply_amount가 absent일 때만 다음 단계로 넘어간다는 뜻이다
- K53: price 허용 폭에서도 over처럼 정해진 것만 본다: 적용할 줄의 pct가 null이면 비율 조건을, abs가 null이면 금액 조건을 보지 않는다. 둘 다 있으면 둘 다 넘지 않아야 허용 안이다. 적용할 줄이 없을 때의 기본값(pct 0, abs 없음, K37)은 비율 조건만 본다

### 5.7 대조 결과와 문서 요약

```
ReconcileResult
  route
  header_rules  [{rule, result, basis, detail}]
  line_rules    [{line_id, rule, result, basis, detail}]
  checks        [{check, scope, result}]
  links         [{line_id, po_line, confirmed_qty, qty_base, remaining_before}]   입고에서 R6·R7이 MATCH인 줄
  invalid_choices [...]
  summary       {state: clean | needs_review | blocked, blocking: [...], review_reasons: [...]}
  input_hashes  입력마다 내용의 해시
  digest        위 전부의 sha256
```

`links.remaining_before`는 max(R, 0)이다.

확정 수량(입고): 그 줄에 사람이 넣은 `ConfirmedQty`가 있으면 마지막 것. 없으면 지금의 다듬은 qty(사람이 고친 값 포함). qty를 읽지 못했으면 비어 있다. `links.qty_base`는 확정 수량을 기본 단위로 바꾼 것이고 승인 때 이것이 쌓인다.

요약. 세 상태는 겹치지 않고 빠짐없다. 위에서부터 본다.

| state | 조건(하나라도) |
|---|---|
| blocked(승인할 수 없음. 보류만 된다) | 갈래가 not_target / 줄이 하나도 없음 / R3, R5, R6, R7, S5, S7 가운데 HUMAN이 남음 / 입고에서 R3이 MATCH가 아님 / 입고에서 R6이 MATCH가 아닌 줄이 있음 / 입고에서 확정 수량이 비어 있는 줄이 있음 / 수주에서 S2가 MATCH가 아님 / 수주에서 qty를 읽지 못했거나 0인 줄이 있음 |
| needs_review(사유를 적어야 승인된다) | blocked가 아니고: MISMATCH가 있음 / R8, R10, S9, S10 가운데 HUMAN이 있음 / 검산 실패가 있음 / "확인 필요" 항목이 있음(납기 제외) / 확정 수량이 명세서 수량 q와 다른 줄이 있음(q를 읽지 못했는데 확정 수량을 넣은 줄 포함) |
| clean | 그 밖 |

- 수주에서 qty가 가려졌거나 0이면 사람이 값을 고쳐 푼다
- 줄 단위로 일부만 승인하는 길은 없다. 이어지지 않는 줄이 있는 문서는 보류한다
- 사유 하나가 그 문서의 `review_reasons` 전부를 덮는다. 사건에는 승인 때의 `review_reasons` 목록이 함께 남는다

#### 못 박음(WI-001 리뷰)

- K1: WITHIN은 요약의 어느 조건에도 들지 않는다. MISMATCH 없이 WITHIN만 있는 문서는 clean이고, 허용 폭 안의 초과 수량은 사유 없이 쌓인다
- K8: `ConfirmedQty`가 있으면 qty가 읽혔는지와 무관하게 그 마지막 값이 확정 수량이다. 없을 때만 지금의 다듬은 qty이고, qty를 읽지 못했으면 비어 있다. qty를 고쳐도 같은 추출 판의 `ConfirmedQty`는 그대로 유효하다. 지우는 길은 없고 새 값을 넣어 덮는다
- K12: state가 blocked면 `review_reasons`는 빈 목록이다. `blocking`에는 성립한 조건을 전부 적는다
- K26: 추출 결과가 있으면 늘 대조 결과를 낸다. 갈래가 not_target이면 규칙, 검산, links가 비고 요약은 blocked(이유 not_target)다. 5.8절 hold의 "대조 결과 없이"는 이 최소 결과를 말한다. 갈래가 not_target이면 `blocking`은 not_target 하나뿐이다(요약 표의 다른 조건은 보지 않는다). 상태가 read_failed인 문서는 옛 추출 판이 있어도 대조 결과가 없다(갈래와 요약도 없다). 그 문서의 보류는 결과가 빈 `DecisionSnapshot`을 쓴다. 요약의 세 상태가 빠짐없다는 말은 상태가 read_failed가 아닌, 추출 결과가 있는 문서에 대한 것이다
- K31: "확정 수량이 비어 있는 줄"은 문서의 모든 줄을 본다
- K33: 대조 결과의 목록 순서: header_rules는 규칙 번호 순, line_rules는 문서의 줄 순서 다음 규칙 번호 순, checks는 줄마다의 C1(줄 순서) 다음 C2~C4, links는 줄 순서, blocking과 review_reasons는 (조건, 규칙, 줄)마다 항목 하나이고 순서는 요약 표의 조건 순서, 그 안에서 문서 단위가 먼저, 다음 줄 순서, 다음 규칙 번호 순이다. invalid_choices는 kind(po, item, po_line, unit, doc_type) 순 다음 target의 줄 순서다. 품번 순과 발주번호 순은 글자의 코드 포인트 순이고, 규칙 번호 순은 번호를 수로 읽은 순이다(R2가 R10보다 앞). 이유 항목의 rule은 R과 S 규칙의 결과에서 나온 조건에만 적고, 그 밖의 조건(검산 실패 포함)은 rule이 비어 있다. R5의 후보는 `code_key`가 같은 품목(품번 순) 다음 품명과 규격이 같은 품목(품번 순)이고 겹치면 앞의 것만 둔다. `code_key`는 문서의 item_code와 품목의 품번(그 거래처의 대응표 품번 포함)에 같은 방식으로 낸다. 수의 글자는 지수 없이, 쓸데없는 0 없이 적는다
- K34: 규칙에 쓰이지 않는 항목(납품 장소, 상호, 품명, 규격, 비고)도 "확인 필요"면 needs_review다. 빠지는 것은 납기뿐이다
- K19: 5.6절의 못 박음에 있다
- K22: 5.4절의 못 박음에 있다

### 5.8 승인 (`ledger.py`)

```
approve(doc_id, row_version, digest, reason, actor) -> Approved | AlreadyApproved | Conflict | NotApprovable
hold(doc_id, row_version, reason, actor) -> Held | Conflict
```

`approve`는 `BEGIN IMMEDIATE` 하나 안에서 순서대로 한다.

1. 문서를 읽는다. approved면 아무것도 쓰지 않고 `AlreadyApproved`. review가 아니면 `NotApprovable`
2. `row_version`이 다르면 `Conflict`
3. 이 트랜잭션 안에서 입력을 전부 다시 읽어 대조를 다시 계산한다. 그 digest가 화면이 보낸 digest와 다르면 `Conflict`. 아무것도 쓰지 않고, 화면은 새 대조 결과를 다시 보여 준다
4. 요약이 blocked면 `NotApprovable`. needs_review인데 사유가 비었으면 `NotApprovable`
5. 대조 결과를 `DecisionSnapshot`으로 쓴다. 입고면 `links`의 줄마다 `Allocation`을 쓴다(`qty_base`)
6. 사건과 사유를 쓰고, 상태를 approved로 바꾸고, `row_version`을 올린다

- digest는 `input_hashes`를 포함한다. `ledger`가 5.6절이 정한 발주들로 좁혀져 있으므로 다른 거래처의 문서가 승인돼도 digest가 바뀌지 않는다. 같은 거래처의 다른 발주가 승인되면 판정이 그대로여도 `Conflict`가 날 수 있다(다시 열면 된다. 보수적인 쪽을 골랐다). 같은 발주 줄의 남은 수량이 바뀌면 판정이 그대로여도 digest가 바뀐다
- 옛 digest로 온 승인은 거절된다. 다시 대조한 화면에서 초과가 불일치로 보이면 사유를 적고 승인할 수 있다(설계 4장)
- 사람이 값을 고치거나, 고르거나, 확정 수량을 넣으면 `row_version`이 오르고 검산과 대조를 다시 돌린다. 다시 읽기로 새 추출 판이 저장될 때도 오른다
- `hold`도 같은 트랜잭션 안에서 그때의 대조 결과를 `DecisionSnapshot`으로 쓰고(갈래가 not_target이거나 읽기에 실패한 문서는 대조 결과 없이), 사건과 사유를 쓰고, 상태를 held로 바꾼다
- 확정 수량은 0 이상의 정수다. 화면에 "명세서는 보낸 쪽의 주장이고, 확정 수량은 사람이 문서를 보고 확정한 수량"이라고 적는다. 실제 입고 수량이라고 부르지 않는다
- 초과 수량(화면과 내보내기): 발주 줄마다 max(처음 입고 + 배분 합 - 발주 수량, 0). 문서 줄의 `over_qty_base`는 승인 때의 max(qty_base - max(R, 0), 0)이다

#### 못 박음(WI-001 리뷰)

- K9: approve의 결과에는 already_approved도 있다. 승인된 문서에 온 approve는 사유, `row_version`, digest를 보기 전에 already_approved다
- K15: 실행 결과와 화면의 발주 줄 수량은 늘 지금 장부로 낸다: 남은 수량 max(R, 0), 초과 수량 max(처음 입고 + 배분 합 - 발주 수량, 0). `DecisionSnapshot`에서 읽는 것은 대조 결과다
- K25: hold는 문서가 review, not_target, read_failed가 아니면 conflict다(아무것도 쓰지 않는다). `row_version`이 다르면 conflict다. digest는 보지 않는다. 빈 사유는 hold를 부르기 전의 입력 검증에서 거절한다(사례의 hold 걸음은 사유가 필수다)
- K36: 공백뿐인 사유는 빈 사유다(approve와 hold 둘 다). 5.8절의 approve는 단계 순서대로 본다: 상태, `row_version`, digest에서 걸리면 그 단계의 결과이고, 사유는 그 뒤 4번에서 본다
- K22: 5.4절의 못 박음에 있다
- K26: 5.7절의 못 박음에 있다
- K27: 5.2절의 못 박음에 있다
- K35: 5.13절의 못 박음에 있다

#### 못 박음(2026-11-24~25)

- K50: K23의 "공백뿐인 값"과 K36의 "공백뿐인 사유"의 공백은 K42와 같이 유니코드 White_Space 성질의 글자다. 그래서 U+001C~U+001F만 든 값이나 사유는 공백뿐이 아니고, U+0085, U+00A0, U+3000만 든 것은 공백뿐이다

### 5.9 읽기 작업 (계획 5.9절에서 세 줄 그대로)

- 거절, 잘린 응답, 꼴이 깨진 응답(뜻 검사 포함)은 바로 실패다(로컬은 꼴이 깨지면 두 번까지 다시 묻고, 그래도 깨지면 실패)
- 실패한 작업은 `Job`에 실패 종류와 함께 남고 문서는 read_failed가 된다. `Extraction`을 만들지 않는다. 빈 결과를 성공으로 저장하는 길이 없다
- 외부 구성의 작업마다 제공사의 주소, 모델 ID, 요청 ID, 쓴 토큰 수를 남긴다. 호출 전에 `CostLedger`의 합이 상한 이상이면 부르지 않고 실패(provider_error, "비용 상한")로 남긴다

### 5.13 내보내기 (계획 5.13절에서 열 목록 그대로)

입고 확인 초안의 열

`doc_id, doc_number, issue_date, supplier_biz_no, supplier_name, po_number, po_line_no, item_code, doc_item_code, item_name, doc_unit, doc_qty, confirmed_qty, base_unit, confirmed_qty_base, remaining_before_base, over_qty_base, doc_unit_price, po_unit_price, line_amount, summary_state, review_reasons, approve_reason, approved_by, approved_at`

수주 등록 초안의 열

`doc_id, doc_number, issue_date, customer_biz_no, customer_name, line_no, item_code, customer_item_code, item_name, spec, unit, qty, base_unit, qty_base, doc_unit_price, list_unit_price, amount, due_date, delivery_place, summary_state, review_reasons, approve_reason, approved_by, approved_at`

#### 못 박음(WI-001 리뷰)

- K35: 내보내기의 remaining_before_base와 over_qty_base는 승인 때의 값이다(`DecisionSnapshot`과 `Allocation`에서 읽는다. 문서 줄의 over_qty_base는 승인 때의 max(qty_base - max(R, 0), 0)). 뒤의 승인으로 바뀌지 않는다. 발주 줄의 지금 초과 수량은 화면과 실행 결과의 po_lines에만 나온다

## 부록 가. 설계와 다르게 둔 곳 가운데 규칙에 든 넷 (계획 2장의 표에서 네 줄 그대로)

| # | 무엇 | 까닭 |
|---|---|---|
| 다 | 값이 가려진 칸: 값을 직접 견주는 규칙은 "비교할 수 없음", 무엇을 찾는 규칙(발주, 품목, 단위)은 "사람이 판단"이다 | 설계 5.1절은 "비교"만 말한다. 찾는 규칙까지 "비교할 수 없음"으로 두면 단위가 가려진 줄이 배분 없이 승인된다 |
| 라 | 확정 수량이 명세서 수량과 다르면 사유를 적어야 승인된다 | 설계 4장 "초과 납품을 사유를 적고 승인"을 확정 수량에도 지키려는 것이다. 판정은 설계대로 명세서 수량으로 한다 |
| 마 | 중복 의심, 단가표에 없는 단가, 수량 0은 "사람이 판단"이되 사유를 적으면 승인된다. 발주·품목·줄 잇기·단위가 풀리지 않은 문서와 한 발주 줄에 문서 줄이 둘인 문서는 승인할 수 없고 보류만 된다 | 설계 7장 "사람이 정한다", 8장 "줄 잇기와 꼭 있어야 하는 값이 풀리지 않은 문서는 승인할 수 없다"를 규칙별로 나눴다 |
| 바 | 같은 파일을 다시 올린 문서는 "불일치(같은 파일)"로 걸리고, 사유를 적으면 승인된다. 전역으로 막지 않는다 | 설계 4장 "두 번 쌓이지 않는다"를 같은 문서의 두 번 승인으로 읽었다. 앞 문서가 잘못 보류된 경우에 다시 올려 처리할 길이 남는다 |

> 덧붙인 안내(규칙 아님). 위 넷이 들어간 자리: 다는 5.6절 R3, R5, R7(수주는 S5, S7)의 "읽지 못함" 줄과 5.2절의 가린 칸 불릿. 라는 5.7절 needs_review의 "확정 수량이 명세서 수량 q와 다른 줄". 마는 5.7절 blocked와 needs_review의 조건, 5.6절 R6의 둘째 줄. 바는 5.6절 R10의 첫 줄과 5.7절 needs_review의 "MISMATCH가 있음".

## 부록 나. 말과 꼴의 키

규칙을 더하지 않는다. 꼴의 키와 그 뜻은 여기와 `mdcontract`가 정한다. K번호가 붙은 줄은 그 못 박음을 꼴로 옮긴 것이다.

| 이 문서의 말 | 정해진 곳 | 꼴(`mdcontract`)의 키 |
|---|---|---|
| 줄 ID | 5.1절 | `line_id` (`p{쪽}-{순서}`). 저장하는 꼴은 쪽과 순서에서 다시 매긴 것과 같은 줄 ID만 받는다 |
| 발주 줄을 가리키는 꼴 | 4장 `Choice` 불릿 | `발주번호#줄번호` (`po_line`) |
| 규칙의 다섯 결과, 근거 | 5.6절, K13 | `result`: `MATCH`, `WITHIN`, `MISMATCH`, `NA`, `HUMAN`. `basis`: `auto`, `human`. "MATCH(human)"은 `result: MATCH`, `basis: human`이고 그 밖은 전부 `basis: auto` |
| 검산의 세 결과 | 5.5절 | `pass`, `fail`, `na`. 5.7절 꼴의 `{check, scope, result}`에 `line_id`를 더했다: C1은 `scope: line`과 그 줄의 `line_id`, C2~C4는 `scope: doc`과 `line_id: null` |
| 갈래 | 5.6절, K20 | `route`: `inbound`, `outbound`, `not_target` |
| 요약의 세 상태 | 5.7절, K12 | `summary.state`: `clean`, `needs_review`, `blocked`. 조건마다 `blocking[].code`, `review_reasons[].code`가 하나씩 있다. blocked면 `review_reasons`는 비어 있다 |
| 요약의 이유 항목 | 5.7절, K33 | `blocking[]`과 `review_reasons[]`의 항목은 `{code, rule, line_id}`이고 (조건, 규칙, 줄)마다 하나다. 한 줄에 "확인 필요" 칸이 여럿이어도, 문서 단위 검산이 여럿 실패해도 항목은 하나다. `rule`은 R과 S 규칙의 결과에서 나온 조건(blocked의 HUMAN 남음, R3·R6·S2가 MATCH가 아님, needs_review의 MISMATCH와 HUMAN)에만 있고 그 밖은 null이다 |
| 대조 결과의 목록 순서 | 5.7절, K33 | 규칙 번호 순은 번호를 수로 읽은 순이다(R2가 R10보다 앞). `header_rules`는 규칙 번호 순, `line_rules`는 줄 순서 다음 규칙 번호 순, `checks`는 줄마다의 C1 다음 C2~C4, `links`는 줄 순서, `blocking`과 `review_reasons`는 요약 표의 조건 순서, 그 안에서 문서 단위 먼저, 다음 줄 순서, 다음 규칙 번호 순. `invalid_choices`는 kind(`po`, `item`, `po_line`, `unit`, `doc_type`) 순 다음 target의 줄 순서 |
| 수의 글자 | K21, K33 | 꼴의 수(`DecimalText`, `IntText`)는 ASCII 숫자 0~9만 쓰고 지수 없이, 쓸데없는 0 없이 적는다 |
| 대상 아닌 문서와 읽기 실패 | 5.7절, K26 | 추출 결과가 있는 걸음은 늘 `reconcile`이 있다. 갈래가 not_target이면 규칙, 검산, `links`가 비고 `summary`는 blocked이며 `blocking`은 `not_target` 하나뿐이다. 상태가 read_failed인 문서는 `reconcile: null`이고 `failure`가 있다. 그 문서를 보류해도 `reconcile`은 null이다 |
| 문서 상태 일곱 | 4장 상태 전이 | `queued`, `reading`, `read_failed`, `review`, `not_target`, `approved`, `held` |
| approve와 hold의 결과 | 5.8절, K9, K25 | `approved`, `already_approved`, `conflict`, `not_approvable`, `held` |
| 승인과 보류 걸음이 보내는 `row_version`과 digest | 5.2절, K27 | 걸음의 꼴에는 키가 없다. 걸음 직전에 그 문서를 새로 연 화면의 값이다 |
| 승인 걸음의 사유와 결과 | 5.8절, K9, K27, K36 | 새로 approved가 된 걸음에서 요약이 needs_review면 그 걸음의 `reason`이 있다. 상태가 review이고 `row_version`과 digest가 맞는(5.8절 1~3단계를 지난) approve가 blocked 문서에 오거나, 사유 없이 needs_review 문서에 오면 not_approvable이다. 그 앞 단계에서 걸리면 그 단계의 결과다. `run-case`의 걸음은 늘 새로 연 화면으로 부르므로(K27) 앞 단계의 conflict가 나오지 않는다. 걸음의 `reason`은 approve에서 null이거나 공백이 아닌 글자가 든 글, hold에서 공백이 아닌 글자가 든 글이다. 사유의 공백은 K42와 같은 유니코드 White_Space 글자다(K50. `mdcontract.is_blank_reason`과 꼴 `NonBlankText`가 같은 글자 집합을 쓴다) |
| 선택의 종류 | 4장 `Choice` | `po`, `item`, `po_line`, `unit`, `doc_type` |
| 남은 수량 R, 초과분 | 5.6절 수량 불릿, K11 | R8 `detail`: 승인 전 남은 수량 `remaining_before`, 남는 수량 `remaining_after`, 초과분 `excess`(전부 기본 단위). R8이 NA면 셋 다 null |
| 줄 잇기와 승인 때 쌓일 수량 | 5.7절 | `links[]`: `line_id`, `po_line`, `confirmed_qty`, `qty_base`, `remaining_before` |
| 발주 줄의 남은 수량과 초과 수량 | 5.8절, K15, K35 | `po_lines[]`: `remaining`(= max(R, 0)), `over_qty`(= max(처음 입고 + 배분 합 - 발주 수량, 0)). 늘 지금 장부로 낸다. 발주 줄의 지금 초과 수량은 여기와 화면에만 나온다 |
| 확정 수량 | 5.7절, K8, K19, K22 | `confirm_qty` 걸음의 `qty`(0 이상의 정수), `links[].confirmed_qty` |
| 사람이 고친 값 | 4장 `FieldEdit` | `edit` 걸음의 `path`, `value` |
| 읽지 못함, 확인 필요 | 5.4절 끝 불릿, K4, K5 | 꼴의 키는 없다. `review_reasons[].code`의 `needs_check`가 확인 필요다 |
| `ledger`, `prior`, `ctx` | 5.6절 첫 불릿 | `input_hashes`의 같은 이름 |
| 명령의 입력 파일 | 5.2절 명령 둘 | `mdcontract.layout`: 사례 입력 폴더(`case_input.yaml`, `docs/<doc_id>/p<n>.png`), 일괄 읽기 폴더(`<doc_id>/p<n>.png`), `--oracle` 폴더(`<doc_id>.json`), `--config` 파일(JSON, `RunInfo.config`와 같은 내용) |
| 실행 결과 | 5.2절 실행 결과 불릿 | `run.json`(`RunInfo`), `step-<n>.json`(`StepOutput`), `doc-<doc_id>.json`(`DocOutput`). 폴더를 읽는 함수는 `mdcontract.layout.load_run_dir`. 로컬의 다시 묻기 통계는 선택 키 `extract_stats`. 모델의 원래 응답은 선택 파일 `raw-<doc_id>.json`(`RawResponses`. 두 명령 모두, 문서마다 많아야 하나, 그 실행의 문서만). `load_run_dir`는 이 파일을 열지 않고 이름만 보며 내용은 `mdcontract.layout.load_raw_responses`가 본다. 평가기는 열지 않는다 |
