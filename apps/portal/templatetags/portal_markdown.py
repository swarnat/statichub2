"""Markdown aus KI-Antworten sicher darstellen."""

from collections.abc import Sequence
from typing import Any

from django import template
from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token

register = template.Library()

Env = dict[str, Any]


def _link(
    renderer: RendererHTML, tokens: Sequence[Token], index: int, options: Any, env: Env
) -> str:
    tokens[index].attrSet("target", "_blank")
    tokens[index].attrSet("rel", "noopener noreferrer")
    return renderer.renderToken(tokens, index, options, env)


def _heading(
    renderer: RendererHTML, tokens: Sequence[Token], index: int, options: Any, env: Env
) -> str:
    """Überschriften der KI ordnen sich unter die Abschnitte der Seite ein."""
    tokens[index].tag = f"h{min(6, int(tokens[index].tag[1]) + 3)}"
    return renderer.renderToken(tokens, index, options, env)


def _parser() -> MarkdownIt:
    # js-default lässt HTML gesperrt. Bilder würden fremde Server vom Browser aus abrufen.
    parser = MarkdownIt("js-default", {"breaks": True}).disable("image")
    # Relative Ziele würden ins Portal statt auf die Website führen.
    parser.validateLink = lambda url: url.lower().startswith(  # type: ignore[method-assign]
        ("https://", "http://", "mailto:")
    )
    parser.add_render_rule("link_open", _link)
    parser.add_render_rule("heading_open", _heading)
    parser.add_render_rule("heading_close", _heading)
    return parser


_PARSER = _parser()


@register.filter
def markdown(value: str) -> SafeString:
    html: str = _PARSER.render(value)
    # Eingebettetes HTML maskiert der Parser, siehe _parser().
    return mark_safe(html)  # nosec B308 B703  # noqa: S308
