"""The ``mda`` command or ``manage.py`` with a scripted model (tests/test_local_runs.py).

``python -m tests.local_probe <script.json> mda|manage <arguments>`` runs the real command
line with the local extractor's configuration, checks and extractor; only the MLX runner is
replaced by ``tests.local_support.FakeRunner`` and the package versions are not looked up.
``script.json`` lists the answers, ``[<text>, <stop reason>]``, for all documents in order.
The last line on standard error says how often the model was loaded and called.
"""

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

from mda.extract import runner_mlx
from mda.extract.local import StopReason
from tests.local_support import Answer, FakeRunner


def main(argv: list[str]) -> int:
    script = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    fake = FakeRunner([Answer(text, StopReason(stop)) for text, stop in script])

    def make(
        model_id: str,
        folder: Path,
        schema: Mapping[str, object],
        max_tokens: int,
        image_tokens: int,
    ) -> FakeRunner:
        fake.model_id = model_id
        return fake

    def installed(versions: Mapping[str, str]) -> None:
        return None

    # The clock of the extractor is the real one here; the runner's seconds are not.
    try:
        with mock.patch.multiple(runner_mlx, MlxRunner=make, check_installed=installed):
            if argv[2] == "mda":
                from mda.cli import main as mda_main

                return mda_main(argv[3:])
            from django.core.management import execute_from_command_line

            execute_from_command_line(["manage.py", *argv[3:]])
            return 0
    finally:
        print(f"probe: {fake.loads} loads, {len(fake.calls)} calls", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
