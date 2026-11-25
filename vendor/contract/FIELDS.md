# FIELDS.md: 추출 결과의 꼴과 항목의 뜻

> 덧붙인 안내(규칙 아님). 아래 "계획 5.1절 그대로" 부분은 승인된 계획 5.1절의 글을 바꾸지 않고 옮긴 것이다. 절 끝의 "못 박음(WI-001 리뷰)"과 "못 박음(2026-11-24~25)"은 그 글이 두 가지로 읽히는 곳을 하나로 정한 해석이고 번호와 근거는 묶음 저장소의 `RULINGS.md`에 있다. 절 번호는 계획의 것을 그대로 쓴다. "5.4절"은 `RULES.md`의 5.4절이다. 꼴의 정본은 `mdcontract/extraction.py`이고, JSON Schema는 `schemas/extraction_result.schema.json`(저장하는 꼴)과 `schemas/model_output.schema.json`(모델이 내는 꼴)이다. 뜻 검사 넷은 `mdcontract/semantic.py`가 하고, 결과의 이름은 차례로 `read_without_value`, `value_without_read`, `page_out_of_range`, `other_with_content`다. 저장하는 꼴은 줄 ID가 쪽과 순서에서 다시 매긴 것과 같아야 받는다(`line_id_errors`). 판정 규칙은 `RULES.md`에 있다.

## 5.1 추출 결과의 꼴과 항목의 뜻 (계획 5.1절 그대로)

```
ExtractionResult                     (저장하는 꼴)
  schema_version   "1"
  doc_type         delivery_note | purchase_order | other
  header           아래 머리 항목마다 Field
  lines            Line의 목록(문서에 적힌 순서)
Line
  line_id          "p{쪽}-{그 쪽에서 위부터 몇째 Line}"  (둘 다 1부터. 코드가 매긴다)
  page             쪽
  item_code, item_name, spec, unit, qty, unit_price, amount, note   각각 Field
Field
  status           read | absent | unreadable
  value            글자 또는 null. status가 read일 때만 값이 있다
  evidence_text    문서에 적힌 글자 그대로. status가 read일 때만
  page             근거 쪽. status가 read나 unreadable일 때
  bbox             {x0,y0,x1,y1} 또는 null. 첫 판은 모델에게 요구하지 않고 늘 null이다
```

- 모델이 내는 꼴은 위에서 `line_id`와 `bbox`를 뺀 것이다. 줄은 적힌 순서대로 내고 `page`를 붙인다. `line_id`는 코드가 쪽과 순서로 매긴다. 겹 2의 줄 ID도 같은 방식이다
- 모든 키는 필수다. 해당 없는 값은 null이다. 판정과 채점은 status만 보고, read가 아니면 value를 읽지 않는다
- `value`의 꼴: 수량·단가·금액은 숫자와 소수점만 든 글자(`1200`). 날짜는 `YYYY-MM-DD`. 그 밖은 적힌 글자에서 이어진 공백을 하나로 줄인 것
- absent는 "그 칸이나 그 값이 문서에 없다", unreadable은 "자리는 있는데 가려져 읽을 수 없다"다
- 뜻 검사(구조 검사와 따로 코드가 한다. 어기면 꼴이 깨진 응답으로 실패다): read인데 value가 비었다, read가 아닌데 value가 있다, page가 문서의 쪽수 밖이다, `doc_type`이 other인데 줄이 있거나 read인 머리 항목이 있다
- 이 꼴이 외부 제공사의 "정해진 꼴 응답" 한도 안에 드는지는 WI-002가 꼴 전체로 실제 호출해 확인한다. 거절되면 전송에 쓰는 꼴만 바꾸고(예: null 대신 빈 글자) 추출기가 위 꼴로 되돌린다. 위 꼴과 겹 2는 바꾸지 않는다

머리 항목의 뜻(`contract/FIELDS.md`의 내용)

| 항목 | 뜻 |
|---|---|
| doc_number | 그 문서 자신의 번호. 거래명세서의 명세서 번호, 발주서의 발주번호 |
| issue_date | 작성일, 거래일, 발주일 |
| supplier_name, supplier_biz_no | 물건을 보내는 쪽(공급자) |
| buyer_name, buyer_biz_no | 물건을 받는 쪽(공급받는자, 발주자) |
| po_number | 거래명세서가 가리키는 발주번호. 어느 칸에 적혀 있든(비고 칸 포함) 뽑고, value는 번호 글자만이다. 발주서에서는 absent다(자기 번호는 doc_number) |
| due_date, delivery_place | 납기, 납품 장소 |
| supply_amount | 이름표가 "공급가액"인 합계 값. 표 아래 합계 줄에서 공급가액 열에 적힌 값도 이것이다 |
| tax_amount | 이름표가 "세액", "부가세"인 값. 합계 줄에서 세액 열에 적힌 값도 이것이다 |
| total_amount | 이름표가 "합계금액", "총액", "총합계"인 값. 문서에 세액 칸이 하나도 없으면 합계 줄의 값은 열의 머리글과 무관하게 이것이다(supply_amount는 absent) |

줄 항목의 뜻

- item_code는 품번이나 품목 코드 칸의 값이다. 품명 칸 안에 섞여 적힌 코드는 item_code로 옮기지 않는다
- 품명과 규격이 한 칸에 두 줄로 적혀 있으면 첫 줄이 item_name, 둘째 줄이 spec이다. 한 칸 한 줄에 함께 적혀 있으면 칸 전체가 item_name이고 spec은 absent다
- amount는 줄의 공급가액이다. 줄마다 적힌 세액 칸은 뽑지 않는다
- 한 품목이 표에서 두 줄을 차지해도 Line은 하나다
- 생성기가 보장하는 것: 쪽을 넘어 이어지는 줄, 쪽 소계, 이월 줄이 없다. 여러 장 문서는 뒤 쪽에도 표의 머리글이 되풀이되고 합계는 마지막 쪽에만 있다. 수와 날짜는 5.4절이 받는 꼴로만 그린다

#### 못 박음(WI-001 리뷰)

- K14: 문서에 세액 칸이 하나도 없으면 total_amount 줄을 따른다(supply_amount는 absent)
- K23: `value`의 꼴은 모델과 겹 2가 따르는 표기 규약이고 검사가 아니다. 어긴 value는 실패가 아니며 5.4가 다듬는다(다듬어지지 않으면 "꼴이 맞지 않음"). 뜻 검사는 넷뿐이다. 그 경계: 쪽 범위는 Line.page와 Field.page 둘 다 본다. 공백뿐인 값은 빈 값이다. read가 아닌데 null이 아닌 값은 전부 위반이다. evidence_text와 page의 "일 때만"은 검사하지 않는다
- K32: 줄의 비고 칸에 발주번호가 적혀 있으면 po_number는 번호만, 그 줄의 note는 칸에 적힌 글자 그대로다(둘 다 read)

#### 못 박음(2026-11-24~25)

- K50: K23의 "공백뿐인 값"과 K36의 "공백뿐인 사유"의 공백은 K42와 같이 유니코드 White_Space 성질의 글자다. 그래서 U+001C~U+001F만 든 값이나 사유는 공백뿐이 아니고, U+0085, U+00A0, U+3000만 든 것은 공백뿐이다
