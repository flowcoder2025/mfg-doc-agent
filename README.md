# mfg-doc-agent

제조 중소기업이 주고받는 거래명세서와 발주서를 읽어 항목을 뽑고, 기준정보와 발주 내역에 대조해 어긋난 곳을 짚고, 사람이 확인해 승인한 것만 내보내는 에이전트의 앱 저장소다.

이 저장소는 **합성 문서만** 다룬다. 실제 회사의 문서, 거래처, 사업자등록번호는 들어 있지 않다. 문서 묶음, 정답, 평가기는 별도의 묶음 저장소(mfg-doc-bench)에 있고, 이 저장소에는 그 계약(contract)의 사본만 들어온다.

## 지금 들어 있는 것

뼈대와 도구, 구조 검사, 읽기 작업의 수명(올리기, 쪽 그림, 읽기 작업과 일꾼, 재생 추출기와 가짜 추출기, `mda extract-batch`), 값 다듬기와 검산, 대조 규칙(입고와 수주의 규칙과 요약, `reconcile.py`는 순수 함수), 외부 추출기(Anthropic API, 구성 키와 지시문 v1·v2, 그림 크기 손잡이, 제한 시간)와 비용 장부(읽기 작업 층의 상한 검사, 저장소 밖의 JSONL 파일 하나), 기준 데이터 적재(`mda load-master`), 고친 값·고른 것·확정 수량을 쓰는 함수, 승인과 보류(`ledger.py`: 배분 기록, 결정 스냅샷, DB 트리거), 사례 실행(`mda run-case`의 모든 걸음), 화면(로그인, 문서함과 올리기, 검토, 승인과 보류, 다시 읽기), 승인한 문서의 CSV 내보내기(입고 확인 초안과 수주 등록 초안)까지다. 로컬 추출기(Apple silicon의 MLX로 도는 모델, `local` extra, `docs/local.md`)는 조정용 표본에서 "된다"로 판정했고(WI-017A), 개발용 전체를 한 번 재어 외부 구성과 나란히 놓았다(WI-017. 값이 있는 칸 2,854 가운데 틀림이 로컬 275, 외부 세 번 3, 2, 2). 외부 구성은 `docs/external_v2.json`(지시문 v2)으로 굳혔다(WI-016, `docs/extract_tuning.md`). 재생 기록(`tests/replay/`)도 이 구성으로 읽은 것이다. 입고 중간 측정(WI-013)은 v1로 읽었다.

| 자리 | 내용 |
|---|---|
| `mda/` | Django 프로젝트(설정 `mda/settings.py`). 문서와 처리, 기준 데이터 테이블 `models.py`, 올리기와 쪽 그림 `pages.py`, 읽기 작업과 일꾼 `jobs.py`(관리 명령 `manage.py worker`, 비용 상한 검사와 장부 쓰기), 구성 파일 `config.py`, 비용 장부 `cost.py`, 일괄 읽기 `batch.py`와 원래 응답 파일 `rawfiles.py`, 재생 기록 짓기 `replay_build.py`, 추출기 `extract/`(외부, 로컬, 재생, 가짜, 공통 뒤처리, 지시문 `prompts/`), 값 다듬기 `normalize.py`, 검산 `checks.py`, 대조 규칙 `reconcile.py`(입력 값 형 `reconcile_inputs.py`, 직렬화 `canonical.py`), 기준 데이터 `master.py`, 값 쓰기 `review_writes.py`, DB에서 대조 입력 짓기 `review_inputs.py`, 승인과 보류 `ledger.py`, 사례 실행 `run_case.py`와 `case_files.py`, `mda` 명령의 SIGTERM 처리 `sigterm.py`, 화면이 읽는 것 `screens.py`, 입고와 수주의 CSV `exports.py`와 수주 줄의 계산 `exports_draft.py`(화면도 쓴다), 코드의 한국어 이름 `labels.py`, 화면 `web/`(뷰, 템플릿, 스타일과 스크립트 파일 하나씩)과 `urls.py` |
| `mda/cli.py` | `mda` 명령. `--version`, `extract-batch`(`docs/JOBS.md`), `load-master`, `run-case`(`docs/RUN_CASE.md`) |
| `tools/sync_contract.py` | 묶음 저장소의 계약 폴더를 `vendor/contract/`로 복사하고 해시를 `vendor/contract.lock.json`에 적는 명령. `--check`는 비교만 한다 |
| `tools/repo_rules/` | 구조 검사 함수들. 기준은 `docs/CHECKS.md` |
| `mda/apps.py` | 앱 설정과 시스템 검사(`mda.E001`: 개발용 비밀 키는 디버그 모드에서만) |
| `scripts/ci.sh` | CI의 단 하나의 정본. `docs/CI.md` |
| `scripts/ci_docker.sh` | 같은 CI를 리눅스 컨테이너에서 돌린다 |
| `scripts/check_local_offline.sh` | 네트워크를 끊고 로컬 추출기로 문서 한 건을 읽어 본다(macOS 전용, CI에서 돌지 않는다) |
| `scripts/check_licenses.py` | 설치된 의존성에 AGPL, GPL, SSPL이 없는지 본다 |
| `tests/` | 단위 시험, SQLite 설정 시험, 구조 검사 |
| `data/world/`, `data/dev/`, `data/demo/`, `tests/replay/` | 합성 데이터. 묶음 저장소에서 복사한 기준 데이터와 개발용 쪽 그림, 묶음의 사례로 만든 시연 장면 여섯의 입력(`data/README.md`), 시연 장면의 쪽 그림을 외부 추출기로 읽어 저장한 재생용 응답(`docs/REPLAY.md`) |
| `vendor/` | 계약 사본(`vendor/contract/`, 패키지 `mdcontract`)과 잠금 파일 `vendor/contract.lock.json` |
| `THIRD_PARTY_LICENSES/` | 딸려 오는 구성요소의 라이선스 글 |

## 실행과 시험

[uv](https://docs.astral.sh/uv/)와 Python 3.12가 필요하다.

```sh
uv sync
uv run mda --version
sh scripts/ci.sh                     # CI 전체(린트, 포맷, mypy, pytest, 라이선스)
sh scripts/ci_docker.sh --worktree   # 같은 것을 ubuntu:24.04 컨테이너에서(Docker 필요)
```

`scripts/ci.sh`의 브라우저 시험은 Playwright의 Chromium을 쓰고 없으면 실패한다(설치 명령은 `docs/CI.md`). Docker 쪽은 브라우저 시험을 빼고 돌며 몇 개를 뺐는지 찍는다.

계약 사본은 `vendor/contract/`에 들어 있고 잠금 파일과 같은지 CI가 매번 본다. 앱은 이 사본을 경로 의존성으로 설치해 `import mdcontract`로 쓴다. 사본은 동기화 명령으로만 바뀐다(`docs/CONTRACT_SYNC.md`).

화면은 `MDA_DATA_DIR`과 `MDA_SECRET_KEY`를 준 셸에서 띄운다. 계정은 명령줄로 만든다(계정 만들기 화면은 없다). 외부에 열지 않는다. 자세한 것은 `docs/WEB.md`에 있다.

```sh
uv run mda load-master data/world/world.yaml      # 기준 데이터. 문서를 올리기 전에
uv run python manage.py createsuperuser           # 계정
uv run python manage.py worker --config <구성 파일>  # 일꾼(docs/JOBS.md)
uv run python manage.py runserver --noreload      # 다른 셸에서
```

## 데이터 폴더는 저장소 밖에 둔다

앱의 SQLite 파일과 실행 중에 생기는 파일은 환경 변수 `MDA_DATA_DIR`이 가리키는 폴더(절대 경로)에 둔다. 저장소 밖의 폴더를 쓰는 것을 전제로 한다. 지정하지 않으면 저장소 안의 `var/`를 쓰고, git은 이 폴더를 무시한다. 그 밖의 설정도 환경 변수로 받는다(`mda/settings.py` 머리 참고). 비밀 키 `MDA_SECRET_KEY`를 주지 않으면 공개된 개발용 값이 쓰이고, 이때는 `MDA_DEBUG=1`이 아니면 시스템 검사를 도는 관리 명령(`runserver`, `migrate` 등)이 `mda.E001`로 멈춘다. 저장소에는 장비에 묶인 경로나 비밀 값을 넣지 않는다(`tools/repo_rules/public_safety.py`가 검사한다).

## 문서

- `docs/STACK.md`: 고정한 판, Django LTS 확인, SQLite 설정을 확인한 방법
- `docs/CONVENTIONS.md`: 코드 규칙(enum과 `assert_never`, 부동소수 금지, 합은 코드에서)
- `docs/CHECKS.md`: 구조 검사마다의 기준
- `docs/CI.md`: CI 실행 방법
- `docs/CONTRACT_SYNC.md`: 계약 사본을 동기화하는 절차
- `docs/spike.md`: 외부 제공사 연결과 로컬 모델의 작은 시험(WI-002) 결과
- `docs/JOBS.md`: 올리기, 쪽 그림, 읽기 작업과 일꾼, 구성 파일과 구성 ID, `mda extract-batch`
- `docs/REPLAY.md`: 재생 추출기의 저장 꼴과 열쇠, 추출의 공통 뒤처리, 외부 실행에서 재생 기록 짓기
- `docs/RECONCILE.md`: 대조 함수 `reconcile`의 입력 값 형과 채우는 곳, 입력 해시와 digest, 갈래별 결과, RULES.md를 더 좁게 읽은 곳
- `docs/EXTERNAL.md`: 외부 추출기의 구성 키, 환경 변수, 요청과 응답, 그림 크기, 제한 시간, 원래 응답
- `docs/local.md`: 로컬 추출기의 설치와 가중치 받기, 구성 키, 다시 묻기, 꼴 강제, 그림 토큰 확인, 시간 한도, 통계, 오프라인 확인
- `docs/cost.md`: 단가, 비용 장부의 꼴과 상한 검사, 비용 추정과 쓴 돈
- `docs/extract_tuning.md`: 손잡이 셋(그림 크기, 생각 깊이, 지시문)을 조정용 표본으로 고르는 절차와 결과
- `docs/RUN_CASE.md`: 기준 데이터 테이블과 `mda load-master`, 고친 값·고른 것·확정 수량을 쓰는 함수, DB에서 짓는 `ledger`와 `prior`, `mda run-case`(종료 코드, 걸음, `--oracle`을 넣는 길)
- `docs/LEDGER.md`: 승인과 보류(`approve`, `hold`의 순서와 결과), 배분 기록과 결정 스냅샷, 사건과 사유, DB 트리거, 두 프로세스 경쟁 시험과 그 요청 꼴
- `docs/WEB.md`: 화면의 URL, 폼 칸, 결과마다의 응답, 응답 머리말, 로컬에서 띄우는 법, 지키지 않는 것

## 라이선스

의존성과 딸려 오는 구성요소의 라이선스 글은 `THIRD_PARTY_LICENSES/`에 둔다. 이 저장소 자체의 라이선스는 공개 전에 정한다.
