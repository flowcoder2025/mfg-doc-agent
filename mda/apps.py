"""App configuration and the project's own system checks."""

from collections.abc import Sequence

from django.apps import AppConfig
from django.conf import settings
from django.core import checks


def check_secret_key(
    app_configs: Sequence[AppConfig] | None, **kwargs: object
) -> list[checks.CheckMessage]:
    """mda.E001: the published development key is used only in debug mode."""
    if settings.SECRET_KEY == settings.DEV_SECRET_KEY and not settings.DEBUG:
        return [
            checks.Error(
                "MDA_SECRET_KEY is not set and debug mode is off.",
                hint="Set MDA_SECRET_KEY, or MDA_DEBUG=1 for local development.",
                id="mda.E001",
            )
        ]
    return []


class MdaConfig(AppConfig):
    name = "mda"

    def ready(self) -> None:
        checks.register(check_secret_key)
