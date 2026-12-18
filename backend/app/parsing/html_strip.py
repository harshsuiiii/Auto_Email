"""Convert email HTML to plain text, dropping anything a human reader would not see."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Comment, Tag

_DROP_TAGS = (
    "script",
    "style",
    "head",
    "noscript",
    "template",
    "iframe",
    "object",
    "embed",
    "svg",
    "canvas",
    "meta",
    "link",
    "title",
    "form",
    "button",
    "input",
    "select",
)
_BLOCK_TAGS = {
    "p",
    "div",
    "br",
    "li",
    "tr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "blockquote",
    "section",
    "article",
    "header",
    "footer",
    "ul",
    "ol",
    "pre",
    "hr",
}
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0+(?:\.0+)?(?:px|pt|em|rem|%)?\s*(?:;|$)"
    r"|opacity\s*:\s*0+(?:\.0+)?\s*(?:;|$)|max-height\s*:\s*0+(?:px)?\s*(?:;|$)",
    re.IGNORECASE,
)
_MAX_HIDDEN_SNIPPETS = 5


@dataclass
class HtmlSanitization:
    """Plain text plus what was removed (feeds the injection heuristics)."""

    text: str
    hidden_text: list[str] = field(default_factory=list)
    hidden_chars: int = 0
    tracking_pixels: int = 0
    images: int = 0
    links: int = 0


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden") or tag.get("aria-hidden") == "true":
        return True
    style = tag.get("style")
    return isinstance(style, str) and bool(_HIDDEN_STYLE.search(style))


def _is_tracking_pixel(img: Tag) -> bool:
    def small(attr: str) -> bool:
        value = str(img.get(attr, "")).strip().lower().removesuffix("px")
        return value.isdigit() and int(value) <= 2

    style = str(img.get("style", "")).replace(" ", "").lower()
    return (small("width") and small("height")) or "display:none" in style


def html_to_text(html: str) -> HtmlSanitization:
    """Render HTML to readable text.

    Removes scripts, styles, comments, hidden elements (display:none, white text,
    zero font size, ...), and images/tracking pixels. Hidden text is reported
    separately (truncated) so it can be flagged but never reaches the model.
    """
    soup = BeautifulSoup(html, "html.parser")
    result = HtmlSanitization(text="")

    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup.find_all(_DROP_TAGS):
        tag.decompose()
    for tag in soup.find_all(True):
        if not isinstance(tag, Tag) or tag.decomposed:
            continue
        if _is_hidden(tag):
            hidden = tag.get_text(" ", strip=True)
            if hidden:
                result.hidden_chars += len(hidden)
                if len(result.hidden_text) < _MAX_HIDDEN_SNIPPETS:
                    result.hidden_text.append(hidden[:200])
            tag.decompose()
    for img in soup.find_all("img"):
        result.images += 1
        if _is_tracking_pixel(img):
            result.tracking_pixels += 1
        alt = str(img.get("alt", "")).strip()
        img.replace_with(f" {alt} " if alt else " ")
    for link in soup.find_all("a"):
        result.links += 1
        href = str(link.get("href", ""))
        label = link.get_text(" ", strip=True)
        # Show the real destination next to the label so mismatches are visible to reviewers.
        if href.startswith(("http://", "https://")) and href not in label:
            link.replace_with(f"{label} <{href}>" if label else href)
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")

    lines = (line.strip() for line in soup.get_text().splitlines())
    text = "\n".join(lines)
    result.text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return result
