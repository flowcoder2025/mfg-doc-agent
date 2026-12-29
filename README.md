# mfg-doc-agent

mfg-doc-agent reads the delivery notes and purchase orders that small manufacturers exchange, checks them against master data and open orders, and points out what does not match. A person reviews every document, and only approved ones are exported as CSV. It is a development case study: every document, company and number in this repository is synthetic, and the application is meant to run on one machine, not as a public service. You can try it without an API key or model weights, because the model's answers for the demo documents are stored in the repository. The code, tests and docs were written by AI coding agents (Claude, run with Claude Code). The rest of this page is in Korean; most files under `docs/` are in English.

## 하는 일

1. PDF나 그림을 올리면 일꾼(worker)이 쪽 그림을 모델에 보내 문서 종류와 칸의 값, 그 값이 적힌 자리의 글자를 받는다.
2. 날짜, 수량, 단위의 꼴을 맞추고(다듬기) 수량 x 단가, 줄 금액의 합, 세액, 합계를 다시 계산한다(검산).
3. 거래처, 품목, 단위, 단가, 중복을 기준 데이터와 앞선 문서에 견준다(대조). 입고(받은 거래명세서)는 우리가 낸 발주의 남은 수량과 단가에, 수주(고객이 보낸 발주서)는 고객 단가표에 견준다.
4. 사람이 쪽 그림 옆에서 값을 고치고 후보에서 발주나 품목을 고른다. 그리고 승인하거나 보류한다. 어긋난 곳이 남은 문서는 사유를 적어야 승인된다. 발주나 품목이 정해지지 않은 문서는 승인되지 않는다.
5. 승인한 문서만 CSV로 나간다. 입고는 입고 확인 초안, 수주는 수주 등록 초안이다.

모델은 읽기만 한다. 검산과 어긋남의 판정은 코드(`mda/checks.py`, `mda/reconcile.py`)가 하며 이때 모델을 부르지 않는다.

## 알아 둘 것

- 합성 문서만 다뤘고 실제 문서로는 확인하지 않았다. 실제 회사의 문서, 거래처, 사업자등록번호는 들어 있지 않다.
- **외부 네트워크에 열면 안 된다.** Django의 `runserver`로 한 장비에서 HTTP로 돈다. 세션 쿠키에 `Secure`가 없다.
- 로그인 시도 횟수의 제한, 역할 구분, 계정을 만드는 화면이 없다. 장비의 계정이나 DB 파일을 가진 사람을 막지 않는다.
- 승인과 보류는 되돌릴 수 없다.
- ERP에 등록하지 않는다. CSV 파일을 줄 뿐이다.
- 문서함은 목록을 열 때마다 그 쪽에 있는 결정되지 않은 문서를 모두 다시 대조하므로 문서가 많으면 느려진다.

나머지는 [`docs/WEB.md`의 "Not guarded"](docs/WEB.md#not-guarded)에 있다.

## 빨리 해 보기 (키와 모델 없이)

[uv](https://docs.astral.sh/uv/)가 필요하다(Python 3.12는 없으면 uv가 받는다). 명령은 저장소의 맨 위 폴더에서 POSIX 셸(sh, bash, zsh)로 친다. macOS에서 확인했다.

**실제 문서는 올리지 않는다.** 올린 그림은 읽기 전에 데이터 폴더에 저장되고 읽기에 실패해도 남는다. 화면에는 지우는 기능이 없다.

여기서는 재생 추출기(`docs/replay.json`)를 쓴다. 이 추출기는 모델을 부르지 않는다. 외부 모델이 시연 문서를 읽은 응답을 저장해 둔 것(`tests/replay/`)을 돌려준다. 그 뒤의 다듬기, 대조, 화면, 내보내기는 실제로 돈다.

### 1. 준비

데이터 폴더는 저장소 밖의 새 폴더로 한다.

```sh
uv sync
export MDA_DATA_DIR="$HOME/mfg-doc-demo"
export MDA_SECRET_KEY="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(50))')"
mkdir -p "$MDA_DATA_DIR"
```

### 2. 기준 데이터

시연 장면의 발주와 단가표는 `data/world/world.yaml`에 없고 장면 파일마다 따로 있다. 아래 명령은 `world.yaml`에 여섯 장면의 발주와 단가표를 더해 데이터 폴더에 `demo-world.yaml`로 저장하고, 그 파일을 DB에 넣는다.

```sh
uv run python - "$MDA_DATA_DIR/demo-world.yaml" <<'PY'
import sys
from pathlib import Path

import yaml

world = yaml.safe_load(Path("data/world/world.yaml").read_text("utf-8"))
for scene in sorted(Path("data/demo").glob("scene-*/case_input.yaml")):
    for table, rows in yaml.safe_load(scene.read_text("utf-8"))["initial_state"].items():
        world[table] += rows
Path(sys.argv[1]).write_text(yaml.safe_dump(world, allow_unicode=True), "utf-8")
PY
uv run mda load-master "$MDA_DATA_DIR/demo-world.yaml"
```

### 3. 계정과 일꾼

로그인할 계정을 만든다. 비밀번호를 두 번 묻는다.

```sh
uv run python manage.py createsuperuser --username demo --email ""
```

일꾼은 아무것도 찍지 않고 계속 돈다.

```sh
uv run python manage.py worker --config docs/replay.json
```

### 4. 화면

다른 셸을 열어 저장소의 맨 위 폴더에서 1의 `export` 두 줄을 다시 친 뒤 띄우고 <http://127.0.0.1:8000/>을 연다. 데이터 폴더는 같아야 한다. 비밀 키는 칠 때마다 새로 만들어지며 셸마다 달라도 된다. 서버를 다른 키로 다시 띄우면 다시 로그인해야 한다. 끝낼 때는 두 셸에서 Ctrl-C를 누른다. 일꾼은 이때 `KeyboardInterrupt` 역추적을 찍고 끝난다.

```sh
uv run python manage.py runserver --noreload
```

문서함에서 `data/dev/<문서 ID>/clean/p1.png`을 올리고 목록의 맨 위 줄을 연다. 상태가 "읽기 대기"나 "읽는 중"이면 새로 고친다. 스캔한 것처럼 만든 그림은 `clean` 대신 `scan`에 있다.

| 장면 | 문서 ID | 해 볼 것과 보이는 것 |
|---|---|---|
| 1. 나눠 받기 | `3fzwt`, `7tr8v` | 발주 100개 가운데 60개를 승인한 뒤 40개를 올리면 남은 수량 40과 일치한다 |
| 2. 단위 환산 | `ccvtv` | 문서는 상자, 발주는 낱개인 줄을 환산해서 견준다 |
| 3. 틀린 금액 | `sh3rf` | 둘째 줄의 금액이 검산에 걸린다. 금액을 `456000`으로 고치면 풀리고 승인할 수 있다 |
| 4. 같은 파일 다시 | `hhfkg`, `qfv73` | 첫 문서를 승인한 뒤 같은 파일을 올리면 중복으로 걸린다. 사유를 적고 보류한다 |
| 5. 발주번호 없음 | `6m8tb` | 승인이 막힌다. 머리 항목의 발주 후보에서 `PO-2611-2703`을 고르면 풀린다 |
| 6. 고객의 발주서 | `h8jzv` | 수주로 읽고 고객 단가표와 견준다. 승인하면 수주 등록 초안 CSV를 받을 수 있다 |

- 장면마다 문서를 표의 순서대로 하나씩 처리한다. 장면끼리는 순서가 없다.
- 같은 데이터 폴더에서 한 장면을 두 번 하면(`clean` 뒤의 `scan`도 같다) 앞선 문서가 남아 있어 중복이나 수량 초과로 걸린다. 장면 5를 다시 하면 앞에서 고른 발주가 후보에 나오지 않는다. 처음부터 하려면 두 셸을 Ctrl-C로 끝내고 1부터 다시 하되 1의 `MDA_DATA_DIR`을 다른 폴더 이름으로 바꿔 친다(예: `"$HOME/mfg-doc-demo-2"`). 4의 다른 셸에도 바꾼 이름을 똑같이 친다. 이름을 그대로 두면 쓰던 폴더라서 2에서 거절된다. 기준 데이터는 빈 DB에만 들어간다.
- 2에서 합친 파일을 만들지 않고 `data/world/world.yaml`을 그대로 넣었으면 장면 1~5는 발주를 찾지 못해 승인이 막히고 장면 6은 단가표 줄이 없어 사유를 적어야 승인된다.
- 표에 없는 그림을 올리면 "읽기 실패"가 되고 실패 내용에 `no stored response for key ...`가 보인다. 저장한 응답이 없다는 뜻이다.

같은 장면을 브라우저로 자동으로 돌리는 시험도 있다(장면마다 새 DB): `uv run playwright install chromium` 뒤에 `uv run pytest tests/test_browser.py`.

## 모델로 읽기

일꾼의 구성 파일을 바꾸면 된다. 일꾼은 데이터 폴더마다 하나만 돈다.

**새 데이터 폴더에서 시작한다.** 위의 1부터 다시 하되 `MDA_DATA_DIR`을 다른 폴더 이름으로 바꿔 치고(예: `"$HOME/mfg-doc-model"`), 화면을 띄우는 셸에도 같은 이름을 친다. 일꾼은 켜지면 앞서 올려 두고 아직 읽지 않은 문서부터 읽는다. 쓰던 폴더에서 외부 구성으로 켜면 그 문서까지 제공사로 나가고 돈이 든다.

### 외부 추출기

Anthropic API로 읽는다(`docs/external_v2.json`). **돈이 들고 쪽 그림이 제공사로 나간다.** 키는 `ANTHROPIC_API_KEY`로만 받는다. 비용 장부 파일의 절대 경로를 `MDA_COST_LEDGER`로 주어야 하고 파일은 미리 만들어 둔다(처음에는 빈 파일). 문서마다 읽기 직전에 장부의 합을 한 번 보고 150달러 이상이면 모델을 부르지 않는다. 그래서 마지막 문서의 비용만큼은 상한을 넘을 수 있다. [`docs/EXTERNAL.md`](docs/EXTERNAL.md), [`docs/cost.md`](docs/cost.md).

```sh
uv run python manage.py worker --config docs/external_v2.json
```

### 로컬 추출기

MLX로 도는 Gemma 4 12B 4비트로 읽는다(`docs/local_start.json`). Apple silicon 전용이다. 키와 비용은 없고 가중치 약 6.8GB를 먼저 받아야 한다. 24GB 메모리의 M4에서 쟀을 때 모델이 메모리를 최대 약 10GB 썼고 문서 하나에 2분에서 10분이 걸렸다. 남은 메모리가 모자라면 돌지 못한다. 설치와 가중치 받기는 [`docs/local.md`](docs/local.md).

```sh
uv run python manage.py worker --config docs/local_start.json
```

## 측정 결과

합성 문서로 만든 개발용 묶음에서 값이 있는 칸 2,854개 가운데 틀리게 읽은 칸의 수다.

| 추출기 | 틀림 |
|---|---|
| 외부 (`docs/external_v2.json`), 세 번 | 3, 2, 2 |
| 로컬 (`docs/local_start.json`), 한 번 | 275 |

지시문을 고를 때 쓴 문서도 이 묶음에 들어 있다. 실제 문서에서 얼마나 맞는지는 재지 않았다. 평가표와 다시 채점하는 방법은 묶음 저장소(mfg-doc-bench)에 있다.

## 폴더

| 층 | 자리 |
|---|---|
| 화면 | `mda/web/`(뷰, 템플릿, 스타일, 스크립트), `mda/screens.py`(화면이 읽는 것), `mda/exports.py`(CSV) |
| 명령 | `mda/cli.py`(`extract-batch`, `run-case`, `load-master`), `manage.py`(`worker`, `runserver`) |
| 읽기 작업 | `mda/pages.py`(올리기, 쪽 그림), `mda/jobs.py`(작업과 일꾼), `mda/config.py`(구성 파일), `mda/cost.py`(비용 장부) |
| 추출기 | `mda/extract/`(외부, 로컬, 재생, 시험용 가짜, 지시문) |
| 순수 함수 | `mda/normalize.py`(다듬기), `mda/checks.py`(검산), `mda/reconcile.py`(대조 규칙) |
| 장부와 DB | `mda/models.py`, `mda/master.py`(기준 데이터), `mda/review_writes.py`(고친 값과 고른 것), `mda/ledger.py`(승인, 보류, 배분 기록) |

| 그 밖의 폴더 | 내용 |
|---|---|
| `data/` | 합성 기준 데이터, 개발용 쪽 그림, 시연 장면 여섯의 입력([`data/README.md`](data/README.md)) |
| `tests/`, `tests/replay/` | 시험, 시연 문서의 저장한 응답 |
| `tools/`, `scripts/` | 구조 검사와 계약 동기화, CI와 라이선스 검사 |
| `vendor/contract/` | 묶음 저장소와 나누는 계약(자료의 꼴과 규칙, `mdcontract`)의 사본. 동기화 명령으로만 바꾼다 |

문서 묶음, 정답, 평가기는 별도의 묶음 저장소에 있고 이 저장소에는 없다.

## 시험과 CI

```sh
uv run playwright install chromium
sh scripts/ci.sh
```

첫 줄은 브라우저 시험에 쓸 Chromium을 받는 것으로 한 번만 하면 된다. CI가 하는 일은 모두 `scripts/ci.sh`에 있다. 린트, 포맷, mypy, pytest, 라이선스 검사를 돌린다. Chromium이 없으면 브라우저 시험은 건너뛰지 않고 실패한다.

같은 것을 ubuntu:24.04 컨테이너에서 돌릴 수도 있다(Docker 필요).

```sh
sh scripts/ci_docker.sh --worktree
```

이 컨테이너와 GitHub Actions는 브라우저 시험을 빼고 돌며 몇 개를 뺐는지 찍는다. 브라우저 시험은 Chromium이 있는 장비에서 `sh scripts/ci.sh`로 돌려야 한다. 자세한 것은 [`docs/CI.md`](docs/CI.md).

## 데이터 폴더와 환경 변수

| 변수 | 뜻 |
|---|---|
| `MDA_DATA_DIR` | SQLite 파일, 쪽 그림, 모델의 원래 응답을 두는 폴더의 절대 경로. 저장소 밖을 전제로 한다. 없으면 저장소 안의 `var/`(git이 무시한다) |
| `MDA_SECRET_KEY` | Django 비밀 키. 없으면 공개된 개발용 값이 쓰이고 `MDA_DEBUG=1`이 아니면 `runserver`, `worker`, `migrate` 같은 명령이 `mda.E001`로 멈춘다 |
| `MDA_DEBUG` | `1`이면 Django 디버그 모드. 기본은 꺼짐 |
| `MDA_ALLOWED_HOSTS` | 쉼표로 나눈 호스트 이름. 기본은 `localhost,127.0.0.1` |
| `ANTHROPIC_API_KEY`, `MDA_COST_LEDGER` | 외부 추출기만 쓴다(위) |

장비에 묶인 경로나 비밀 값은 저장소에 넣지 않는다(`tools/repo_rules/public_safety.py`가 검사한다).

## 문서

- 쓰는 법: [`WEB.md`](docs/WEB.md) 화면과 CSV, [`JOBS.md`](docs/JOBS.md) 올리기, 일꾼, 구성 파일, `extract-batch`, [`RUN_CASE.md`](docs/RUN_CASE.md) 기준 데이터와 `run-case`
- 추출기: [`EXTERNAL.md`](docs/EXTERNAL.md) 외부, [`local.md`](docs/local.md) 로컬, [`REPLAY.md`](docs/REPLAY.md) 재생, [`cost.md`](docs/cost.md) 비용 장부와 쓴 돈, [`extract_tuning.md`](docs/extract_tuning.md) 외부 구성을 고른 과정, [`spike.md`](docs/spike.md) 처음의 작은 시험
- 판정과 승인: [`RECONCILE.md`](docs/RECONCILE.md) 대조 함수, [`LEDGER.md`](docs/LEDGER.md) 승인, 보류, 배분 기록, [`RULES.md`](vendor/contract/RULES.md) 규칙의 정의(계약)
- 개발: [`CONVENTIONS.md`](docs/CONVENTIONS.md) 코드 규칙, [`CHECKS.md`](docs/CHECKS.md) 구조 검사, [`CI.md`](docs/CI.md), [`STACK.md`](docs/STACK.md) 고정한 버전, [`CONTRACT_SYNC.md`](docs/CONTRACT_SYNC.md) 계약 동기화

## 만든 이

코드, 시험, 문서는 AI 코딩 에이전트(Claude Code로 돌린 Claude)가 썼고 리뷰는 다른 Claude 에이전트와 OpenAI의 Codex가 했다. 사람(의뢰인)은 무엇을 만들지, 쓸 모델과 비용의 상한, 측정을 돌릴지, 공개와 라이선스를 정했다. 성능을 잴 때 쓴 합성 문서와 채점의 정답은 앱을 만든 것과 다른 에이전트가 묶음 저장소에서 만들었다. 앱을 만드는 에이전트에게는 그 정답을 보지 않게 지시했다. 절차로만 나눴고 기술로 막지는 않았다. 이 저장소의 시험 코드는 앱을 만든 에이전트가 썼고 대조 시험의 기대값 일부는 계약의 예시(`vendor/contract/examples/`)에서 옮겼다. 코드 주석과 커밋 글의 "주 세션", "coordinating session"과 `docs/`의 "the maintainer", "the measurement side"는 모두 계획과 판정과 측정을 맡은 AI 에이전트 세션을 가리킨다. `plan 5.4` 같은 번호는 이 저장소에 없는 계획 문서의 절이다.

## 라이선스

이 저장소의 라이선스는 Apache-2.0이다([`LICENSE`](LICENSE), [`NOTICE`](NOTICE)). `vendor/contract/`는 묶음 저장소(mfg-doc-bench)에 있는 계약의 사본이고 그 저장소의 라이선스도 Apache-2.0이다.

딸려 오는 구성요소의 라이선스 글은 [`THIRD_PARTY_LICENSES/`](THIRD_PARTY_LICENSES/README.md)에 있다. `tests/fixtures/licenses/`의 세 파일은 라이선스 검사를 시험하려고 둔 FSF의 GPL, LGPL 원문이고 각 파일에 적힌 복제 조건을 따른다.

`scripts/check_licenses.py`는 설치된 패키지의 라이선스 정보를 AGPL, GPL, SSPL로 판정하면 실패한다. 판정하는 방법은 그 파일의 머리에 있다. 판정하지 못한 패키지는 라이선스 글을 직접 읽고 `scripts/license_allowlist.toml`에 버전과 까닭을 적어야 통과한다. 로컬 추출기를 설치할 때 받는 SciPy가 그런 예로, 휠에 GCC 런타임 예외가 붙은 GPL 라이브러리가 들어 있다([`docs/local.md`](docs/local.md)).
