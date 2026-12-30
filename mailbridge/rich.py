"""Outgoing email fragments only. No remote resources or executable styles."""

import re
from html.parser import HTMLParser
import nh3

TAGS = set(
    "img a b strong i em u s del ins sub sup mark small p br div span blockquote ul ol li h1 h2 h3 h4 h5 h6 pre code hr table caption thead tbody tfoot tr th td address section footer header figure figcaption dl dt dd".split()
)
COLOR = r"(?:#[a-f0-9]{3}(?:[a-f0-9]{3})?|[a-z]{1,24}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\))"
SIZE = r"(?:0|\d{1,3}(?:\.\d{1,2})?(?:px|pt|em|rem|%))"
STYLES = {
    "color": COLOR,
    "background-color": COLOR,
    "background": COLOR,
    "font-size": SIZE,
    "font-family": r"[a-z ,'-]{1,90}",
    "font-weight": "normal|bold|[1-9]00",
    "font-style": "normal|italic|oblique",
    "text-align": "left|center|right|justify",
    "text-decoration": "none|underline|line-through",
    "vertical-align": "top|middle|bottom|baseline",
    "line-height": r"(?:[1-3](?:\.\d{1,2})?|" + SIZE + ")",
    "border-collapse": "collapse|separate",
    "width": SIZE,
    "max-width": SIZE,
    "white-space": "normal|pre-wrap|pre|nowrap",
    "list-style-type": "disc|circle|square|decimal|lower-alpha|upper-alpha",
}
for side in ("", "-left", "-right", "-top", "-bottom"):
    for prop in ("margin", "padding"):
        STYLES[prop + side] = rf"{SIZE}(?: +{SIZE}){{0,3}}"
    STYLES["border" + side] = (
        rf"(?:none|0|{SIZE} +(solid|double|dashed|dotted) +{COLOR})"
    )


def attribute(tag, key, value):
    if key == "style":
        safe = []
        for rule in value.split(";"):
            name, _, val = rule.partition(":")
            name = name.strip().lower()
            val = val.strip()
            if name in STYLES and re.fullmatch(STYLES[name], val, re.I | re.ASCII):
                safe.append(f"{name}: {val}")
        return "; ".join(safe) or None
    if key == "src":
        return value if re.fullmatch(r"cid:[A-Za-z0-9_.-]{1,64}", value) else None
    if key == "href":
        if not re.fullmatch(r"(?:https?://|mailto:)[^\s\\]+", value, re.I):
            return None
    if key in ("colspan", "rowspan", "width", "height") and not re.fullmatch(
        "[1-9][0-9]{0,2}", value
    ):
        return None
    return value


def clean(html, *, allow_images=True):
    if not html:
        return None
    if len(html) > 100000:
        raise ValueError("HTML exceeds 100000 characters")
    result = nh3.clean(
        html,
        tags=TAGS if allow_images else TAGS - {"img"},
        attributes={
            "*": {"style"},
            "img": {"src", "alt", "width", "height"},
            "a": {"href"},
            "td": {"colspan", "rowspan"},
            "th": {"colspan", "rowspan"},
        },
        attribute_filter=attribute,
        url_schemes={"https", "http", "mailto", "cid"},
        url_relative="deny",
    )
    if len(result) > 100000 or not text(result):
        raise ValueError(
            "Include visible text in the formatted message (max 100000 characters)"
        )
    return result


class Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.link = None
        self.images = set()

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "img" and "src" in dict(attrs):
            self.images.add(dict(attrs)["src"][4:])
            if dict(attrs).get("alt"):
                self.parts.append("[" + dict(attrs)["alt"] + "]")
        if tag == "a":
            self.link = dict(attrs).get("href")
        if tag == "li":
            self.parts.append("\n- ")
        if tag in ("br", "hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "a" and self.link:
            self.parts.append(" <" + self.link + ">")
            self.link = None
        if tag in ("td", "th"):
            self.parts.append("\t")
        if (
            tag
            in "p div tr h1 h2 h3 h4 h5 h6 blockquote li pre address section header footer caption dl dt dd".split()
        ):
            self.parts.append("\n")


def text(fragment):
    parser = Plain()
    parser.feed(fragment)
    parser.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def quote_text(quote, original=None):
    from html import escape

    return (
        "<hr><blockquote><pre>"
        + escape(quote)
        + "</pre>"
        + (original or "")
        + "</blockquote>"
    )


def forward(intro, suffix):
    result = intro + suffix
    if len(result) > 100000:
        raise ValueError("Formatted forward exceeds HTML limit")
    return result


def validate_images(payload):
    ids = [a["inline_id"] for a in payload["attachments"] if "inline_id" in a]
    parsed = Plain()
    parsed.feed(payload.get("html") or "")
    parsed.close()
    if len(ids) != len(set(ids)) or set(ids) != parsed.images:
        raise ValueError(
            "Each cid: image requires one matching inline_id attachment and vice versa"
        )


def check_image(cid, mime, data):
    signatures = {
        "image/png": (b"\x89PNG\r\n\x1a\n",),
        "image/jpeg": (b"\xff\xd8\xff",),
        "image/gif": (b"GIF89a", b"GIF87a"),
    }
    if not re.fullmatch("[A-Za-z0-9_.-]{1,64}", cid) or not data.startswith(
        signatures.get(mime, ())
    ):
        raise ValueError("Use a simple inline_id and matching PNG, JPEG or GIF data")


def check_plain(body):
    """Catch a common assistant mistake: markup sent as plain text shows as code."""
    if re.match(r"\s*<(?:!doctype html|html|body)\b", body, re.I) or re.fullmatch(
        r"\s*<(?:h[1-6]|p|div|table)\b[^>]*>.*</[a-z0-9]+>\s*", body, re.I | re.S
    ):
        raise ValueError(
            "Body is plain text but contains HTML. Put the markup in the html input and leave body out"
        )
