"""The HTML page around a rendered document."""

import html
from functools import lru_cache
from pathlib import Path

from pygments.formatters import HtmlFormatter

_STYLE = Path(__file__).resolve().parent.parent / "data" / "style.css"

# Nothing is fetched from the network: images come from disk or are inline.
_CSP = "default-src 'none'; img-src file: data:; media-src file: data:; style-src 'unsafe-inline'"


@lru_cache(maxsize=None)
def _css():
    light = HtmlFormatter(style="default").get_style_defs(".highlight")
    dark = HtmlFormatter(style="github-dark").get_style_defs(".highlight")
    return "\n".join(
        [
            f"@media (prefers-color-scheme: light), print {{ {light} }}",
            f"@media screen and (prefers-color-scheme: dark) {{ {dark} }}",
            _STYLE.read_text(encoding="utf-8"),
            ".highlight { background: var(--soft) !important; }",
        ]
    )


def page(title, body):
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
        f"<title>{html.escape(title)}</title><style>{_css()}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )
