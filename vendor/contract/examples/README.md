# 계약 예시

손으로 쓴 예시다. 꼴 다섯(추출 결과, 세계, 사례와 세 겹 정답, 대조 결과, 실행 결과)을 다 덮는다. 어느 파일이 어느 꼴인지는 `index.json`에 있고, 시험(T-CON 1, T-CON 6)이 이 목록대로 읽어 검사한다.

| 파일 | 꼴 | 내용 |
|---|---|---|
| `example_world.yaml` | 세계 | 예시 전용의 작은 세계. 상호는 지어낸 것이고 사업자등록번호는 검증 자리가 틀린 번호다 |
| `example_model_output_normal.json` | 모델이 내는 꼴 | 아래 정상 명세서를 모델이 낸 꼴(줄 ID와 bbox 없음) |
| `example_extraction_normal.yaml` | 추출 결과 | 정상 거래명세서, 두 쪽, 줄 셋 |
| `example_extraction_masked.yaml` | 추출 결과 | 발주번호와 단가가 가려진 명세서 |
| `example_extraction_other.yaml` | 추출 결과 | 대상 아닌 문서(doc_type other) |
| `bad/` | 추출 결과 | 뜻 검사에 하나씩 걸리는 나쁜 예시 넷 |
| `example_run_extract_batch/` | 실행 결과 | `extract-batch`의 결과. 한 문서는 읽기 성공, 한 문서는 읽기 실패(malformed). 두 문서 다 원래 응답 파일(`raw-<doc_id>.json`)이 있다: 성공한 문서는 호출 하나, 실패한 문서는 시간 초과(본문 없음) 뒤 다시 시도한 호출이 꼴이 깨진 응답 |
| `example_manifest.json` | 묶음 목록 | 아래 이어지는 사례 하나의 묶음 목록 |
| `example_continuing/` | 사례, 사례 입력, 세 겹 정답, 실행 결과 | 한 발주 줄에 문서 셋이 이어지는 사례. 걸음 여섯 종류가 다 나온다 |
| `example_not_target_and_failure/` | 사례, 세 겹 정답, 실행 결과 | 대상 아닌 문서(올림 뒤 보류)와, 기록된 실행에서 읽기에 실패한 문서(올림 뒤 보류). 실행 결과는 RULES.md K26대로: 대상 아닌 문서는 최소 대조 결과, 읽기 실패는 대조 결과 없음 |
| `example_crossing/` | 사례, 세 겹 정답 | 같은 발주 줄의 두 문서가 엇갈린 사례(A 올림, B 올림, A 승인, B 승인). RULES.md K27대로 B의 승인은 A가 쌓인 뒤의 대조로 판정된다 |
| `example_layout/` | 명령의 입력 폴더 | `run-case`의 사례 입력 폴더, `extract-batch`의 폴더, `--oracle` 폴더, `--config` 파일. 쪽 그림은 1x1 PNG다 |

- 이어지는 사례의 기대(`example_expected.yaml`)는 `RULES.md`를 손으로 따라 적었다. 실행 결과(`run/`)는 그와 따로 적었고, 채점되는 키가 기대와 맞는지 시험이 본다
- 실행 결과와 묶음 목록의 해시(`sha256`, `input_hashes`, `digest`)와 커밋은 꼴을 보이려는 자리표시다. 실제 내용에서 계산한 값이 아니다. 다만 `input_hashes`는 걸음 사이에 바뀌어야 하는 키만 바뀐다(고치기는 `doc`, 고르기는 `choices`, 확정 수량은 `confirmed`, 앞 문서의 승인은 `ledger`. `master`와 `rules`는 사례 안에서 같다)
- 묶음과 앱이 쓰는 실제 파일 이름(`case.yaml`, `visible.yaml`, `expected.yaml`, `source.yaml`)을 예시에 쓰지 않는다. 예시는 앞에 `example_`를 붙인다
- YAML에서 `value`처럼 글자여야 하는 칸은 따옴표로 감싼다. 감싸지 않은 `2026-11-03`이나 `60`은 날짜나 수로 읽혀 꼴에 맞지 않는다
