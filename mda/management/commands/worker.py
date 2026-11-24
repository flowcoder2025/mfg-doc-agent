"""``manage.py worker``: the process that runs read jobs (plan 5.9).

It takes the lock file in the data folder and ends at once (exit code 1) when
another worker holds it. Holding the lock, it turns jobs left running by a dead
worker into ``interrupted`` failures, then runs queued jobs one at a time with
the extractor named by ``--config``.
"""

import argparse
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from mda.config import ConfigError, build_extractor, load_config
from mda.jobs import WorkerLockHeld, run_worker


class Command(BaseCommand):
    help = "Run read jobs (one worker per data folder)."

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--config", required=True, help="extractor configuration (JSON)")
        parser.add_argument("--once", action="store_true", help="exit when no queued job is left")
        parser.add_argument(
            "--poll", type=float, default=2.0, help="seconds between looks for new jobs"
        )

    def handle(self, *args: object, **options: object) -> None:
        config_path = options["config"]
        poll = options["poll"]
        if not isinstance(config_path, str) or not isinstance(poll, float):
            raise CommandError("bad arguments")
        try:
            config = load_config(Path(config_path))
        except ConfigError as error:
            raise CommandError(str(error)) from error
        extractor = build_extractor(config)
        try:
            results = run_worker(extractor, config, once=bool(options["once"]), poll_seconds=poll)
        except WorkerLockHeld as error:
            raise CommandError(f"not started: {error}") from error
        for result in results:
            kind = "" if result.failure_kind is None else f" ({result.failure_kind.value})"
            self.stdout.write(f"job {result.job_id}: {result.status.value}{kind}")
