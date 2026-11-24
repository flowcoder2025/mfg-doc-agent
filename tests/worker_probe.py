"""A worker process whose extractor waits (T-JOB 4).

``python -m tests.worker_probe <started file> <release file>`` runs
``mda.jobs.run_worker`` (the function behind ``manage.py worker``) once with an
extractor that writes the started file, then waits until the release file
exists before answering like the fake extractor. The data folder comes from
``MDA_DATA_DIR``. Exit code 0 after the jobs ran, 1 when another worker holds
the lock.
"""

import os
import sys
import time
from pathlib import Path

from mdcontract.enums import FailureKind

from mda.extract import ExtractOptions, ExtractOutcome, Failure
from mda.extract.fake import FakeExtractor

WAIT_SECONDS = 60


class WaitingExtractor:
    def __init__(self, started: Path, release: Path) -> None:
        self.started = started
        self.release = release

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        self.started.write_text("started\n", encoding="utf-8")
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.release.exists():
            if time.monotonic() > deadline:
                return Failure(FailureKind.TIMEOUT, "probe was never released", None)
            time.sleep(0.05)
        return FakeExtractor().extract(pages, opts)


def main(argv: list[str]) -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mda.settings")
    import django

    django.setup()
    from mda.config import parse_config
    from mda.jobs import WorkerLockHeld, run_worker

    config = parse_config({"extractor": "fake"})
    try:
        run_worker(WaitingExtractor(Path(argv[1]), Path(argv[2])), config, once=True)
    except WorkerLockHeld:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
