"""``uv run python -m tools.field_guide``: write the two files of ``docs/guide/``."""

from tools.field_guide.build import GUIDE_MD, INDEX_HTML, guide_md, index_html

for path, text in ((INDEX_HTML, index_html()), (GUIDE_MD, guide_md())):
    path.write_text(text, encoding="utf-8", newline="\n")
    print(path, len(text.encode()), "bytes")
