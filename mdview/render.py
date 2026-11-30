"""Markdown to HTML. No GTK here, so it can be tested on its own."""

import html
import re
from collections import namedtuple

from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import find_lexer_class
from pygments.lexers._mapping import LEXERS

Rendered = namedtuple("Rendered", "body heading")

_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
_URL = re.compile(r"https?://[^\s<>\"'`]+")
_TASK = re.compile(r"\A\[([ xX])\]\s+")


# Built-in lexers only: looking an unknown name up in get_lexer_by_name imports
# every third-party plugin, which can take seconds.
_LEXERS = {alias: entry[1] for entry in LEXERS.values() for alias in entry[2]}


def _highlight(code, lang, _attrs):
    name = _LEXERS.get(lang.lower())
    if not name:
        return ""  # markdown-it escapes it itself
    lexer = find_lexer_class(name)()
    inner = highlight(code, lexer, HtmlFormatter(nowrap=True))
    return f'<pre class="highlight"><code>{inner}</code></pre>\n'


def slugify(text):
    """The anchor GitHub would give a heading."""
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")


def _plain_text(inline):
    return "".join(
        t.content for t in inline.children or [] if t.type in ("text", "code_inline")
    )


def _trim_url(url):
    """Drop the punctuation that ends a sentence, not the URL."""
    while url:
        last = url[-1]
        if last in ".,;:!?*_~":
            url = url[:-1]
        elif last in ")]}" and url.count(last) > url.count({")": "(", "]": "[", "}": "{"}[last]):
            url = url[:-1]
        else:
            break
    return url


def _text(content):
    token = Token("text", "", 0)
    token.content = content
    return token


def _linkify(children):
    out, depth = [], 0
    for token in children:
        if token.type == "link_open":
            depth += 1
        elif token.type == "link_close":
            depth -= 1
        if token.type != "text" or depth:
            out.append(token)
            continue
        text, done = token.content, 0
        for match in _URL.finditer(text):
            url = _trim_url(match.group())
            opening = Token("link_open", "a", 1)
            opening.attrSet("href", url)
            out += [_text(text[done : match.start()]), opening, _text(url), Token("link_close", "a", -1)]
            done = match.start() + len(url)
        out.append(_text(text[done:]) if done else token)
    return out


def _core_rule(state):
    seen = {}
    tokens = state.tokens
    for i, token in enumerate(tokens):
        if token.type != "inline":
            continue
        before = tokens[i - 1]
        if before.type == "heading_open":
            slug = slugify(_plain_text(token))
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            before.attrSet("id", f"{slug}-{count}" if count else slug)
        children = token.children
        if before.type == "paragraph_open" and i >= 2 and tokens[i - 2].type == "list_item_open":
            match = children and children[0].type == "text" and _TASK.match(children[0].content)
            if match:
                box = Token("html_inline", "", 0)
                checked = "" if match[1] == " " else " checked"
                box.content = f'<input type="checkbox" disabled{checked}> '
                children[0].content = children[0].content[match.end() :]
                tokens[i - 2].attrSet("class", "task")
                children = [box] + children
        token.children = _linkify(children)


def _parser():
    parser = MarkdownIt("commonmark", {"html": True, "highlight": _highlight})
    parser.enable(["table", "strikethrough"])
    parser.core.ruler.push("mdview", _core_rule)
    return parser


def render(text):
    """Return the HTML body of a Markdown document and its first heading."""
    prefix = ""
    match = _FRONT_MATTER.match(text)
    if match:
        prefix = f'<pre class="front-matter"><code>{html.escape(match[1])}</code></pre>\n'
        text = text[match.end() :]
    parser = _parser()
    env = {}
    tokens = parser.parse(text, env)
    heading = next(
        (
            _plain_text(tokens[i + 1]).strip()
            for i, t in enumerate(tokens)
            if t.type == "heading_open"
        ),
        None,
    )
    return Rendered(prefix + parser.renderer.render(tokens, parser.options, env), heading or None)


def window_title(name, heading):
    return f"{heading} — {name}" if heading else name
