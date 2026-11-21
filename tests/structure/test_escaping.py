"""Escaping rules in Python code (tools/repo_rules/escaping.py), and the Django
settings that keep autoescaping on."""

import textwrap

import pytest
from django.template import Context, Engine, engines
from django.template.backends.django import DjangoTemplates
from django.utils.deprecation import RemovedInDjango60Warning
from django.utils.html import format_html

from tools.repo_rules import escaping
from tools.repo_rules.common import REPO_ROOT


def test_repository_escaping_rules() -> None:
    assert escaping.check_repo(REPO_ROOT) == []


REVIEW_R3 = textwrap.dedent(
    """
    from django.template import Context, Template
    from django.utils.html import format_html

    def cell(value: str) -> str:
        return format_html(f"<td>{value}</td>")

    def inline(value: str) -> str:
        return Template("{{ v|safe }}").render(Context({"v": value}))

    def unescaped(value: str) -> str:
        return Template("{{ v }}").render(Context({"v": value}, autoescape=False))
    """
)


def test_review_reproduction_is_caught() -> None:
    messages = [v.message for v in escaping.check_source(REVIEW_R3, "render.py")]
    assert any("format string must be a constant" in m for m in messages)
    assert any("safe/safeseq filter" in m for m in messages)
    assert any("autoescape must stay True" in m for m in messages)


@pytest.mark.parametrize(
    "source",
    [
        "from django.utils.html import format_html as fh\nx = fh('<b>' + name + '</b>')",
        "from django.utils import html\nx = html.format_html(template, name)",
        "from django.utils.html import format_html\nx = format_html()",
        "from django.utils.html import format_html_join\nx = format_html_join('', fmt, rows)",
        "from django.template import Engine\ne = Engine(autoescape=False)",
        "e = make_engine(autoescape=flag)",
        "TEMPLATES = [{'OPTIONS': {'autoescape': False}}]",
        "class Cell:\n    def __html__(self) -> str:\n        return '<b>x</b>'",
        "class Cell:\n    __html__ = str",
        "T = '{% autoescape off %}{{ x }}{% endautoescape %}'",
        "T = '{{ rows|safeseq }}'",
        # Codex 2: autoescape switched off by assignment
        "def r(context: Context) -> None:\n    context.autoescape = False",
        "def r(context: Context) -> None:\n    context.autoescape: bool = False",
        "def r(engine: Engine, flag: bool) -> None:\n    engine.autoescape = flag",
        "def r(context: Context) -> None:\n    context.autoescape &= False",
        "def r(context: Context) -> None:\n    setattr(context, 'autoescape', False)",
        "OPTIONS = {}\nOPTIONS['autoescape'] = False",
        "def r(context: Context) -> None:\n    context.autoescape, x = False, 1",
        "def r(context: Context) -> None:\n    object.__setattr__(context, 'autoescape', False)",
        # Codex 3: a keyword format string that is not a constant
        "from django.utils.html import format_html\nx = format_html(format_string=f'<b>{v}</b>')",
        "from django.utils.html import format_html_join\n"
        "x = format_html_join('', format_string=row_template, args_generator=rows)",
    ],
)
def test_planted_is_caught(source: str) -> None:
    assert escaping.check_source(source, "x.py"), source


@pytest.mark.parametrize(
    "source",
    [
        "from django.utils.html import format_html\nx = format_html('<b>{}</b>', name)",
        "from django.utils.html import format_html_join as j\nx = j('', '<li>{}</li>', r)",
        "from django.template import Engine\ne = Engine(autoescape=True)",
        "TEMPLATES = [{'OPTIONS': {'autoescape': True}}]",
        "T = '{{ value }}'",
        "JS = 'if (a || safe) {}'",
        # Codex 3: constant format strings by keyword
        "from django.utils.html import format_html\n"
        "x = format_html(format_string='<b>{name}</b>', name=value)",
        "from django.utils.html import format_html_join\n"
        "x = format_html_join('', format_string='<li>{}</li>', args_generator=rows)",
        "def r(context: Context) -> None:\n    context.autoescape = True",
        # strings that are not templates (re-review Minor 8)
        "import re\nP = re.compile(r'^(lax|safe)$')",
        "HELP = 'mode: fast|safe'",
        'def f() -> None:\n    """Never use |safe here."""',
    ],
)
def test_clean_passes(source: str) -> None:
    assert escaping.check_source(source, "x.py") == [], source


def test_format_html_without_arguments_fails_the_tests() -> None:
    """pyproject.toml turns RemovedInDjango60Warning into an error, so the
    deprecated call raises here instead of warning."""
    with pytest.raises(RemovedInDjango60Warning):
        format_html("<td>x</td>")


def test_template_engines_keep_autoescape() -> None:
    """The engines Django actually built: every one is a Django-template engine
    with autoescape on. No engine is configured yet; the web work adds one."""
    for backend in engines.all():
        assert isinstance(backend, DjangoTemplates), type(backend)
        assert backend.engine.autoescape is True


def test_why_the_assignment_rule_exists() -> None:
    """Codex R2: the same input is escaped by a normal Context and passed raw
    once ``context.autoescape`` is assigned False."""
    template = Engine().from_string("{{ value }}")
    normal = Context({"value": "<b>raw</b>"})
    assert template.render(normal) == "&lt;b&gt;raw&lt;/b&gt;"
    switched = Context({"value": "<b>raw</b>"})
    switched.autoescape = False
    assert template.render(switched) == "<b>raw</b>"
