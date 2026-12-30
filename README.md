# mfg-doc-agent

부품을 받는 회사에는 거래명세서가 옵니다. 담당자는 그 종이를 보면서 우리가 낸 발주와 수량이 맞는지, 단가가 맞는지, 지난번에 이미 받은 것은 아닌지 확인합니다. mfg-doc-agent는 이 확인을 돕는 웹 앱입니다. 문서를 읽고 발주 내역과 비교해 어긋난 곳을 보여 주고, 담당자가 승인한 문서만 CSV로 내보냅니다.

![검토 화면. 왼쪽에 거래명세서, 오른쪽에 읽은 값과 어긋난 곳이 나온다](docs/images/review.png)

둘째 줄의 금액이 수량 x 단가와 달라서 걸린 문서입니다. 아래 "빨리 해 보기"의 여섯 장면을 모두 담은 [시연 영상](../../releases/tag/v0.1.0)도 있습니다(5분 13초, 소리 없음).

100개를 발주했는데 60개가 먼저 왔다고 하겠습니다. 이 명세서를 승인하면 남은 수량이 40개로 줄고, 다음에 온 40개짜리 명세서는 남은 수량과 맞는 것으로 나옵니다. 문서에는 상자로, 발주에는 낱개로 적힌 품목은 환산해서 비교합니다. 고객이 보낸 발주서를 올리면 고객 단가표와 비교합니다.

AI 모델은 문서에 적힌 값을 읽는 데만 씁니다. 맞는지 틀리는지는 코드가 판정하고, 어느 규칙에 걸렸는지 화면에 나옵니다.

개발 사례로 만든 프로젝트입니다. 저장소에 있는 문서, 회사, 숫자는 모두 지어낸 것이고 실제 문서로는 확인하지 않았습니다.

제조 현장에서 참고하거나 고쳐 쓰려는 분을 위해 [현장 가이드](docs/guide/GUIDE.md)를 따로 적었습니다. 거래처마다 양식이 다를 때, 단위가 여러 가지일 때, ERP에 올려야 할 때 무엇을 바꿔야 하는지 정리했습니다. 명세서의 숫자를 고치면 판정이 바로 바뀌는 화면도 있습니다. 저장소 소개(About)에 있는 주소로 열거나, `docs/guide/index.html`을 받아서 브라우저로 여세요.

> **In English:** reads Korean delivery notes and purchase orders, checks them against open orders and price lists, and exports what a person approved as CSV. Synthetic data only. The demo runs without an API key. Written by AI coding agents (Claude Code). Most files under `docs/` are in English.

## 쓰기 전에

- **실제 문서는 올리지 마세요.** 올린 그림은 읽기에 실패해도 데이터 폴더에 남고, 화면에서 지울 수 없습니다.
- **외부 네트워크에 열지 마세요.** 한 컴퓨터에서 쓰는 Django 개발 서버(`runserver`)입니다. HTTPS도, 로그인 시도 제한도, 권한 구분도 없습니다.
- 승인과 보류는 되돌릴 수 없습니다.
- ERP에 등록하지는 않습니다. CSV 파일까지만 만듭니다.

그 밖의 한계는 [`docs/WEB.md`의 "Not guarded"](docs/WEB.md#not-guarded)에 정리해 두었습니다.

## 빨리 해 보기

API 키나 모델이 없어도 됩니다. 모델이 시연 문서를 읽은 응답을 저장소에 저장해 두었고, 시연에서는 그 응답을 다시 씁니다. 읽은 다음의 비교, 화면, 승인, CSV는 실제로 돕니다.

[uv](https://docs.astral.sh/uv/)를 설치하고 저장소 맨 위 폴더에서 시작하세요. macOS에서 확인했습니다.

### 1. 준비

데이터 폴더는 저장소 밖에 새로 만듭니다.

```sh
uv sync
export MDA_DATA_DIR="$HOME/mfg-doc-demo"
export MDA_SECRET_KEY="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(50))')"
mkdir -p "$MDA_DATA_DIR"
```

### 2. 발주와 단가표 넣기

시연에 쓰는 발주와 단가표는 장면마다 파일이 따로 있습니다. 하나로 합쳐서 DB에 넣습니다.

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

### 3. 계정을 만들고 워커 켜기

비밀번호를 두 번 물어봅니다.

```sh
uv run python manage.py createsuperuser --username demo --email ""
```

워커는 올라온 문서를 차례로 읽는 프로세스입니다. 아무것도 출력하지 않는 것이 정상이니 켜 둔 채로 다음으로 넘어가세요.

```sh
uv run python manage.py worker --config docs/replay.json
```

### 4. 화면 열기

터미널을 하나 더 열어 저장소 맨 위 폴더로 간 다음, 1번의 `export` 두 줄을 다시 실행하고 서버를 켭니다. `MDA_DATA_DIR`은 두 터미널에서 같아야 합니다.

```sh
uv run python manage.py runserver --noreload
```

<http://127.0.0.1:8000/>에 로그인해서 `data/dev/<문서 ID>/clean/p1.png`을 올리고, 목록 맨 위에 생긴 문서를 엽니다. 아직 "읽기 대기"라면 새로 고치세요.

| 장면 | 문서 ID | 해 볼 것 |
|---|---|---|
| 1. 나눠 받기 | `3fzwt`, `7tr8v` | 발주 100개 중 60개를 승인하고 나머지 40개를 올립니다. 남은 수량 40개와 맞습니다 |
| 2. 단위 환산 | `ccvtv` | 문서는 상자, 발주는 낱개입니다. 환산해서 비교합니다 |
| 3. 틀린 금액 | `sh3rf` | 둘째 줄 금액이 계산과 다릅니다. `456000`으로 고치면 승인할 수 있습니다 |
| 4. 같은 파일 다시 | `hhfkg`, `qfv73` | 첫 문서를 승인하고 같은 파일을 또 올리면 중복으로 걸립니다. 사유를 적고 보류하세요 |
| 5. 발주번호 없음 | `6m8tb` | 승인이 막힙니다. "발주 고르기"에서 `PO-2611-2703`을 고르면 풀립니다 |
| 6. 고객의 발주서 | `h8jzv` | 고객 단가표와 비교합니다. 승인하면 수주 등록용 CSV 초안을 받을 수 있습니다 |

문서가 둘인 장면은 적힌 순서대로 처리하세요. 같은 장면을 두 번 하면 앞에서 올린 문서 때문에 중복이나 수량 초과로 걸립니다. 처음부터 다시 하는 방법과 막혔을 때 볼 것은 [`docs/DEMO.md`](docs/DEMO.md)에 있습니다.

## 모델로 읽기

워커를 켤 때 설정 파일만 바꾸면 됩니다. **시연하던 데이터 폴더는 쓰지 말고 새 폴더로 1번부터 다시 하세요.** 서버를 켜는 터미널의 `MDA_DATA_DIR`도 같은 새 폴더로 바꿉니다. 워커는 켜지자마자 밀린 문서부터 읽습니다. 쓰던 폴더에서 외부 모델로 켜면 거기 남은 문서까지 밖으로 나가고 돈이 듭니다.

### Claude (외부)

**문서 그림이 Anthropic으로 전송되고 요금이 나옵니다.** `ANTHROPIC_API_KEY`에 키를, `MDA_COST_LEDGER`에 비용을 적을 파일의 절대 경로를 넣습니다. 이 파일은 빈 파일로 미리 만들어 두어야 합니다. 쌓인 비용이 150달러가 되면 모델을 더 부르지 않습니다. 다만 문서를 읽기 직전에만 확인하기 때문에 마지막 한 건만큼은 넘을 수 있습니다. 자세한 내용은 [`docs/EXTERNAL.md`](docs/EXTERNAL.md)와 [`docs/cost.md`](docs/cost.md)에 있습니다.

```sh
uv run python manage.py worker --config docs/external_v2.json
```

### Gemma (로컬)

Apple silicon Mac에서 Gemma 4 12B(4비트)를 MLX로 돌립니다. 요금은 없고 약 6.8GB를 내려받아야 합니다. 메모리 24GB인 M4에서 모델이 메모리를 최대 10GB쯤 썼고, 문서 하나에 2분에서 10분이 걸렸습니다. 설치 방법은 [`docs/local.md`](docs/local.md)에 있습니다.

```sh
uv run python manage.py worker --config docs/local_start.json
```

## 얼마나 맞나

지어낸 개발용 문서에서 값 2,854개를 읽은 결과입니다.

| 모델 | 틀리게 읽은 값 |
|---|---|
| Claude Opus 5.5, 세 번 | 3개, 2개, 2개 |
| Gemma 4 12B 4비트, 한 번 | 275개 |

Gemma는 이 밖에 값 12개를 놓쳤고, 비어 있는 칸 34곳에 값을 지어냈습니다. Claude는 둘 다 없었습니다.

Claude가 틀린 것은 전부 회사 이름의 한 글자였습니다. "여우볕산업"을 "여우별산업"으로 읽는 식입니다. 앱은 거래처를 사업자등록번호로 찾기 때문에 이름이 틀려도 판정에는 걸리지 않습니다. 고객이 보낸 발주서라면 등록된 이름과 다르다고 화면에 표시해 주지만, 거래명세서에는 그 표시가 없습니다. 그대로 승인하면 틀린 이름이 CSV에 들어갑니다. 문서번호, 회사 이름, 품명, 규격, 납기, 납품 장소는 사람이 직접 봐야 합니다.

지시문을 고를 때 쓴 문서도 이 안에 들어 있습니다. 개발에 쓰지 않은 문서로 측정한 결과와 채점 방법은 같은 계정의 mfg-doc-bench 저장소에 있습니다.

## 코드 둘러보기

| 위치 | 내용 |
|---|---|
| `mda/web/`, `mda/screens.py` | 화면 |
| `mda/jobs.py`, `mda/pages.py` | 올리기, 읽기 작업, 워커 |
| `mda/extract/` | 모델 호출(외부, 로컬, 저장한 응답)과 지시문 |
| `mda/normalize.py`, `mda/checks.py`, `mda/reconcile.py` | 값 정리, 금액 검산, 발주·단가표와 비교 |
| `mda/ledger.py`, `mda/exports.py` | 승인과 보류 기록, CSV |
| `data/` | 지어낸 기준 데이터와 문서 그림 |
| `vendor/contract/` | mfg-doc-bench와 함께 쓰는 자료 형식과 규칙. 직접 고치지 않고 동기화 명령으로 받습니다 |
| `docs/` | 사용법과 내부 설명. [목록](docs/README.md) |

## 테스트

```sh
uv run playwright install chromium
sh scripts/ci.sh
```

린트, 타입 검사, 테스트, 라이선스 검사를 한 번에 돌립니다. Chromium은 처음 한 번만 받으면 됩니다. Docker로도 돌릴 수 있지만 브라우저 테스트는 빠집니다([`docs/CI.md`](docs/CI.md)).

```sh
sh scripts/ci_docker.sh --worktree
```

## 환경 변수

| 변수 | 설명 |
|---|---|
| `MDA_DATA_DIR` | DB, 문서 그림, 모델 응답을 저장할 폴더의 절대 경로. 저장소 밖으로 잡으세요. 없으면 저장소 안의 `var/`를 씁니다 |
| `MDA_SECRET_KEY` | Django 비밀 키. 없으면 `runserver`와 `worker`가 `mda.E001` 오류로 멈춥니다(`MDA_DEBUG=1`일 때 제외) |
| `MDA_DEBUG` | `1`이면 Django 디버그 모드. 기본은 꺼짐 |
| `MDA_ALLOWED_HOSTS` | 쉼표로 구분한 호스트 이름. 기본은 `localhost,127.0.0.1` |
| `ANTHROPIC_API_KEY`, `MDA_COST_LEDGER` | Claude로 읽을 때만 씁니다 |

## 누가 만들었나

코드, 테스트, 문서는 AI 코딩 에이전트(Claude Code)가 썼고, 리뷰는 다른 Claude 에이전트와 OpenAI Codex가 맡았습니다. 사람은 무엇을 만들지, 어떤 모델을 쓰고 비용을 얼마까지 쓸지, 측정을 돌릴지, 공개할지를 정했습니다.

채점용 문서와 정답은 앱을 만든 에이전트와 다른 에이전트가 만들었습니다. 앱을 만든 에이전트에게는 정답을 보지 말라고 지시했지만 기술로 막지는 않았습니다. 정답을 사람이 하나씩 확인하지도 않았습니다.

## 라이선스

[Apache-2.0](LICENSE). 함께 들어 있는 구성요소의 라이선스는 [`THIRD_PARTY_LICENSES/`](THIRD_PARTY_LICENSES/README.md)에 있습니다.
