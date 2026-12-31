"""Allowlist HTML/CSS sanitizers for admin-authored cutscenes and stories.

The sanitizer parses HTML with the standard library parser (which decodes
character references) and rebuilds a small, structurally safe subset.  It is
intended for server-side storage and again on delivery, so legacy rows that
were stored before sanitization are cleaned before reaching any browser.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_HTML_CHARS = 200_000
MAX_CSS_CHARS = 100_000

ALLOWED_TAGS = {
    "div", "span", "section", "article", "header", "footer", "main", "aside",
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "strong", "b", "em",
    "i", "u", "s", "small", "mark", "code", "pre", "blockquote", "ul", "ol",
    "li", "dl", "dt", "dd", "figure", "figcaption", "details", "summary",
    "button", "time", "label", "table", "thead", "tbody", "tfoot", "tr", "th",
    "td", "a",
}

VOID_TAGS = {"br", "hr"}

# Elements whose entire contents are dropped, not merely their tags.
DROP_CONTENT_TAGS = {
    "script", "style", "iframe", "object", "embed", "applet", "template",
    "svg", "math", "form", "input", "textarea", "select", "option", "meta",
    "link", "base", "frame", "frameset", "title", "noscript", "portal",
    "canvas", "audio", "video", "source", "track", "marquee", "xmp",
    "plaintext", "listing", "foreignobject", "annotation-xml",
}

ALLOWED_ATTRS = {
    "class", "id", "hidden", "role", "title", "tabindex", "disabled", "type",
    "name", "value", "for", "aria-label", "aria-hidden", "aria-live",
    "aria-describedby", "aria-labelledby", "colspan", "rowspan", "scope",
    "href", "target", "rel", "datetime", "open",
}

ATTR_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9:_-]{0,63}$")
SAFE_HREF_SCHEMES = {"http", "https", "mailto"}


def _safe_href(value: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    # Browsers ignore control characters inside URL schemes; do the same
    # before classifying the scheme, and reject embedded NUL/control bytes.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in raw):
        return None
    compact = re.sub(r"[\s\u00a0]+", "", raw)
    try:
        parsed = urlsplit(compact)
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme not in SAFE_HREF_SCHEMES:
        return None
    if not parsed.netloc and scheme != "mailto":
        return None
    return raw


class _AllowlistHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open_tags: list[str] = []
        self.skip_tag: str | None = None
        self.skip_depth = 0
        self.bytes_written = 0

    def _attrs(self, tag: str, attrs) -> list[tuple[str, str]]:
        cleaned: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw_name, raw_value in attrs:
            name = (raw_name or "").strip().lower()
            if not name or name in seen:
                continue
            if name.startswith("on") or name in {"style", "srcdoc", "formaction",
                                                "xlink:href", "xmlns", "srcset"}:
                continue
            if name.startswith("data-") and re.fullmatch(r"data-[a-z0-9_-]{1,48}", name):
                pass
            elif name not in ALLOWED_ATTRS:
                continue
            value = "" if raw_value is None else str(raw_value)
            if name == "href":
                safe = _safe_href(value)
                if safe is None:
                    continue
                value = safe
            if name in {"target", "rel"} and tag != "a":
                continue
            if name == "target" and value.lower() != "_blank":
                continue
            if len(value) > 4096:
                value = value[:4096]
            seen.add(name)
            cleaned.append((name, value))
        if tag == "a" and any(n == "target" and v.lower() == "_blank" for n, v in cleaned):
            cleaned = [(n, v) for n, v in cleaned if n != "rel"]
            cleaned.append(("rel", "noopener noreferrer"))
        return cleaned

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if self.skip_tag is not None:
            if tag == self.skip_tag:
                self.skip_depth += 1
            return
        if tag in DROP_CONTENT_TAGS:
            self.skip_tag = tag
            self.skip_depth = 1
            return
        if tag not in ALLOWED_TAGS:
            return
        cleaned = self._attrs(tag, attrs)
        rendered = "".join(
            f' {name}="{html.escape(value, quote=True)}"' for name, value in cleaned
        )
        self.out.append(f"<{tag}{rendered}>")
        if tag not in VOID_TAGS:
            self.open_tags.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = (tag or "").lower()
        if self.skip_tag is not None:
            return
        if tag in DROP_CONTENT_TAGS or tag not in ALLOWED_TAGS:
            return
        if tag in VOID_TAGS:
            self.handle_starttag(tag, attrs)
            return
        # Self-closing non-void HTML element: emit a balanced empty element.
        cleaned = self._attrs(tag, attrs)
        rendered = "".join(
            f' {name}="{html.escape(value, quote=True)}"' for name, value in cleaned
        )
        self.out.append(f"<{tag}{rendered}></{tag}>")

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if self.skip_tag is not None:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth <= 0:
                    self.skip_tag = None
            return
        if tag not in ALLOWED_TAGS or tag in VOID_TAGS:
            return
        if tag not in self.open_tags:
            return
        # Close intervening tags so malformed nesting cannot escape a wrapper.
        while self.open_tags:
            current = self.open_tags.pop()
            self.out.append(f"</{current}>")
            if current == tag:
                break

    def handle_data(self, data):
        if self.skip_tag is not None or not data:
            return
        self.out.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        return

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def unknown_decl(self, data):
        return

    def result(self) -> str:
        while self.open_tags:
            self.out.append(f"</{self.open_tags.pop()}>")
        return "".join(self.out)


def sanitize_html(raw: str | None) -> str:
    """Return a safe allowlisted HTML fragment (never raw script/event attrs)."""
    if not raw:
        return ""
    text = str(raw)
    if len(text) > MAX_HTML_CHARS:
        text = text[:MAX_HTML_CHARS]
    parser = _AllowlistHTMLParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        # Fail closed on parser errors.
        return ""
    return parser.result()


_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL | re.IGNORECASE)
_CSS_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CSS_IMPORT_RE = re.compile(r"@(?:import|namespace|charset|-moz-document|document)\b[^;]*(?:;|$)", re.IGNORECASE)
_CSS_URL_RE = re.compile(r"url\s*\([^)]*\)", re.IGNORECASE)
_CSS_URL_OPEN_RE = re.compile(r"url\s*\(", re.IGNORECASE)
_CSS_EXPRESSION_RE = re.compile(r"expression\s*\([^)]*\)", re.IGNORECASE)
_CSS_FUN_RE = re.compile(r"-(?:moz|webkit)-binding\s*:[^;}]*", re.IGNORECASE)
_CSS_DANGER_TOKEN_RE = re.compile(
    r"(?:javascript|vbscript|data)\s*:|-moz-binding\b|behavior\s*:|expression\s*\("
    r"|(?:-webkit-)?image-set\s*\(|cross-fade\s*\(|element\s*\(|</style|<!--|-->",
    re.IGNORECASE,
)


def sanitize_css(raw: str | None) -> str:
    """Remove CSS constructs that can load/execute external resources.

    Backslash escapes are stripped iteratively (so escaped spellings such as
    ``\\75 rl(...)`` cannot reassemble into a dangerous token), as are
    comments and control characters; declarations are then checked again.
    """
    if not raw:
        return ""
    text = str(raw)[:MAX_CSS_CHARS]
    for _ in range(8):
        previous = text
        text = _CSS_COMMENT_RE.sub("", text)
        text = text.replace("\\", "")
        text = _CSS_CONTROL_RE.sub("", text)
        text = re.sub(r"[<>]", "", text)
        text = _CSS_IMPORT_RE.sub("", text)
        text = _CSS_URL_RE.sub("", text)
        text = _CSS_URL_OPEN_RE.sub("", text)
        text = _CSS_EXPRESSION_RE.sub("", text)
        text = _CSS_FUN_RE.sub("", text)
        text = _CSS_DANGER_TOKEN_RE.sub("", text)
        if text == previous:
            break
    return text.strip()
