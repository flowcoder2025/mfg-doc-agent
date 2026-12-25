"""Extractor call sites, and imports of the provider SDK and the local model's packages
(``tools/repo_rules/extract_call_sites.py``): the repository passes, honest code passes,
planted violations are caught."""

from pathlib import Path

import pytest

from tools.repo_rules import extract_call_sites
from tools.repo_rules.common import REPO_ROOT

CALL = extract_call_sites.CALL_SITE
SDK = extract_call_sites.SDK_SITE
RUNNER = extract_call_sites.RUNNER_SITE


def test_repository_calls_extractors_only_in_the_job_layer() -> None:
    assert extract_call_sites.check_repo(REPO_ROOT) == []


def test_the_rules_have_something_to_find_in_the_repository() -> None:
    """The three allowed places do what the rules are about (so a pass means something):
    the job layer calls extract, the provider layer imports the SDK, the runner imports
    the local model's packages."""
    jobs = (REPO_ROOT / CALL).read_text(encoding="utf-8")
    sdk = (REPO_ROOT / SDK).read_text(encoding="utf-8")
    assert extract_call_sites.check_source(jobs, "mda/web/views.py") != []
    assert extract_call_sites.check_source(sdk, "mda/extract/external.py") != []
    runner = (REPO_ROOT / RUNNER).read_text(encoding="utf-8")
    found = extract_call_sites.check_source(runner, "mda/extract/local.py")
    assert {v.message.split(" ")[0].split(".")[0] for v in found} == {
        "huggingface_hub",
        "mlx",
        "mlx_vlm",
    }


HONEST = [
    ("mda/jobs.py", "def f(extractor, p, o):\n    return extractor.extract(p, o)\n"),
    (
        "mda/extract/provider_anthropic.py",
        "import anthropic\nimport httpx2\nfrom anthropic.types import X\n",
    ),
    (
        "mda/extract/runner_mlx.py",
        "import importlib\ndef load():\n    import mlx.core\n    import transformers\n"
        "    return importlib.import_module('mlx_vlm.utils')\n",
    ),
    ("mda/config.py", "from mda.extract import runner_mlx\nx = runner_mlx.RUNNER\n"),
    ("mda/config.py", "import importlib.metadata\nv = importlib.metadata.version('mlx')\n"),
    ("mda/batch.py", "mlx = 'transformers'\nx = {'mlx_vlm': 1}\n"),
    ("tests/test_x.py", "import mlx_vlm\n"),
    ("mda/extract/fake.py", "class F:\n    def extract(self, pages, opts):\n        return None\n"),
    ("mda/extract/__init__.py", "class E:\n    def extract(self, pages, opts) -> None: ...\n"),
    ("mda/config.py", "import mda.extract.fake\nx = mda.extract.fake.FakeExtractor()\n"),
    ("mda/config.py", "from mda.extract import external\ny = external.load_prompt('v1')\n"),
    ("mda/config.py", "from mda import extract\nz = extract.ExtractOptions\n"),
    ("mda/config.py", "import importlib.metadata\nv = importlib.metadata.version('anthropic')\n"),
    ("mda/batch.py", "'''Calls extractor.extract(pages, opts) through the jobs.'''\n# .extract(\n"),
    ("mda/web/views.py", "anthropic_note = 'httpx2'\nextract_count = 1\nx = o.extract_all\n"),
    ("tests/test_x.py", "import httpx2\ndef t(e):\n    return e.extract([], None)\n"),
    ("tools/repo_rules/x.py", "def f(run):\n    run.extract(1)\n"),
    ("vendor/contract/x.py", "import anthropic\n"),
]


@pytest.mark.parametrize(("rel", "source"), HONEST)
def test_honest_code_passes(tmp_path: Path, rel: str, source: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert extract_call_sites.check_files(tmp_path, [rel]) == []


PLANTED = [
    (
        "mda/web/views.py",
        "def f(extractor, pages, opts):\n    return extractor.extract(pages, opts)\n",
    ),
    ("mda/batch.py", "def f(e):\n    fn = e.extract\n    return fn\n"),
    ("mda/batch.py", "def f(e, p, o):\n    return getattr(e, 'extract')(p, o)\n"),
    ("mda/cli.py", "import functools\ndef f(e, p):\n    return functools.partial(e.extract, p)\n"),
    ("mda/extract/external.py", "def f(e, p, o):\n    return e.extract(p, o)\n"),
    ("scripts/x.py", "def f(e):\n    e.extract([], None)\n"),
    ("manage.py", "def f(e):\n    e.extract([], None)\n"),
    ("mda/jobs.py", "import anthropic\n"),
    ("mda/extract/external.py", "from anthropic import Anthropic\n"),
    ("mda/extract/external.py", "from anthropic.types import ImageBlockParam\n"),
    ("mda/web/x.py", "import httpx2\n"),
    ("mda/web/x.py", "import httpx\n"),
    ("mda/web/x.py", "import httpx2 as h\n"),
    ("mda/web/x.py", "import importlib\nm = importlib.import_module('anthropic')\n"),
    ("mda/web/x.py", "m = __import__('httpx2')\n"),
    ("mda/web/x.py", "import importlib\ndef f(n):\n    return importlib.import_module(n)\n"),
    ("mda/web/x.py", "def f():\n    import anthropic\n    return anthropic\n"),
    ("scripts/y.py", "from httpx2 import Client\n"),
    ("mda/extract/local.py", "import mlx\n"),
    ("mda/extract/local.py", "import mlx.core as mx\n"),
    ("mda/extract/local.py", "from mlx_vlm import load\n"),
    ("mda/extract/local.py", "from mlx_vlm.generate import stream_generate\n"),
    ("mda/config.py", "def f():\n    import transformers\n    return transformers\n"),
    ("mda/web/x.py", "import importlib\nm = importlib.import_module('llguidance.hf')\n"),
    ("scripts/x.py", "m = __import__('huggingface_hub')\n"),
    ("mda/extract/provider_anthropic.py", "import huggingface_hub\n"),
    ("mda/extract/runner_mlx.py", "import anthropic\n"),
    ("mda/extract/runner_mlx.py", "import importlib\ndef f(n):\n    importlib.import_module(n)\n"),
]


@pytest.mark.parametrize(("rel", "source"), PLANTED)
def test_planted_violations_are_caught(tmp_path: Path, rel: str, source: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    found = extract_call_sites.check_files(tmp_path, [rel])
    assert found != []
    assert all(v.path == rel for v in found)
