"""Template autoescape rules. The repository has no templates yet, so the
repository test only shows the check runs; the planted tests show it bites."""

from pathlib import Path

import pytest

from tools.repo_rules import templates
from tools.repo_rules.common import REPO_ROOT


def test_repository_templates_do_not_disable_escaping() -> None:
    assert templates.check_repo(REPO_ROOT) == []


@pytest.mark.parametrize(
    "line",
    [
        "{{ item.name|safe }}",
        "{{ item.name | safe }}",
        "{{ rows|safeseq }}",
        "{% autoescape off %}{{ x }}{% endautoescape %}",
        "{%- autoescape OFF -%}",
        "{% autoescape false %}",  # Jinja spelling
        "{% filter safe %}{{ x }}{% endfilter %}",
        "{% filter force_escape|safe %}{{ x }}{% endfilter %}",
    ],
)
def test_planted_template_lines_are_caught(line: str) -> None:
    assert templates.check_text(line, "t.html")


@pytest.mark.parametrize(
    "line",
    [
        "{{ item.name }}",
        "{{ item.name|escape }}",
        "{% autoescape on %}{{ x }}{% endautoescape %}",
        "{{ item.safety_note }}",
        "<script>if (a || safe) {}</script>",  # JavaScript, not a filter
    ],
)
def test_clean_template_lines_pass(line: str) -> None:
    assert templates.check_text(line, "t.html") == []


def test_planted_tree(tmp_path: Path) -> None:
    (tmp_path / "mda" / "web" / "templates").mkdir(parents=True)
    (tmp_path / "mda" / "web" / "templates" / "review.txt").write_text(
        "{{ note|safe }}\n", encoding="utf-8"
    )
    (tmp_path / "page.html").write_text("ok\n{% autoescape off %}\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("{{ x|safe }} in docs is not a template\n", encoding="utf-8")
    found = templates.check_repo(tmp_path)
    assert {(v.path, v.line) for v in found} == {
        ("mda/web/templates/review.txt", 1),
        ("page.html", 2),
    }
