from __future__ import annotations

import html
import posixpath
import re
from html.parser import HTMLParser

from models import XhtmlResource


def strip_namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def normalize_zip_path(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/"))


def join_zip_path(base_dir: str, href: str) -> str:
    href = href.split("#", 1)[0]
    return normalize_zip_path(posixpath.join(base_dir, href)) if base_dir else normalize_zip_path(href)


def strip_html_tags(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def html_to_preview_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", value)
    value = re.sub(r"(?i)<br\s*/?>", "\n", value)
    value = re.sub(r"(?i)</(p|div|section|article|header|footer|main|nav|aside)>", "\n\n", value)
    value = re.sub(r"(?i)</(h[1-6]|li|tr|blockquote)>", "\n", value)
    value = re.sub(r"(?i)<li\b[^>]*>", "- ", value)
    value = re.sub(r"(?i)<(p|div|section|article|header|footer|main|nav|aside|h[1-6]|tr|blockquote)\b[^>]*>", "\n", value)
    value = re.sub(r"(?is)<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def extract_xhtml_title(content: str) -> str:
    if not content:
        return ""

    for pattern in (
        r"(?is)<title[^>]*>(.*?)</title>",
        r"(?is)<h1[^>]*>(.*?)</h1>",
        r"(?is)<h2[^>]*>(.*?)</h2>",
        r"(?is)<h3[^>]*>(.*?)</h3>",
    ):
        match = re.search(pattern, content)
        if match:
            return strip_html_tags(match.group(1))
    return ""


def extract_body(content: str) -> str:
    match = re.search(r"(?is)<body\b[^>]*>(.*?)</body>", content)
    return match.group(1).strip() if match else content.strip()


def slice_body_by_anchors(content: str, start_fragment: str = "", end_fragment: str = "") -> str:
    body = extract_body(content)
    start = find_anchor_offset(body, start_fragment) if start_fragment else 0
    if start < 0:
        start = 0
    end = find_anchor_offset(body, end_fragment, start + 1) if end_fragment else -1
    return body[start:end].strip() if end > start else body[start:].strip()


def find_anchor_offset(content: str, fragment: str, start: int = 0) -> int:
    if not fragment:
        return -1
    escaped = re.escape(fragment)
    pattern = rf"""(?is)<[^>]+(?:id|name)\s*=\s*["']{escaped}["'][^>]*>"""
    match = re.search(pattern, content[start:])
    return start + match.start() if match else -1


def text_char_count(content: str) -> int:
    return len(strip_html_tags(extract_body(content)))


def normalize_resource_href(href: str, source_zip_path: str) -> str:
    href = href.strip()
    if not href:
        return ""
    if re.match(r"(?i)^(https?:|mailto:|data:|javascript:)", href) or href.startswith("#"):
        return href

    path, separator, fragment = href.partition("#")
    query = ""
    if "?" in path:
        path, query = path.split("?", 1)
        query = f"?{query}"

    base_dir = posixpath.dirname(source_zip_path)
    normalized = normalize_zip_path(posixpath.join(base_dir, path))
    return f"{normalized}{query}{separator}{fragment}" if separator else f"{normalized}{query}"


class CleanXhtmlParser(HTMLParser):
    BLOCK_TAGS = {
        "article", "aside", "blockquote", "body", "div", "footer",
        "header", "main", "nav", "ol", "p", "section", "table",
        "tbody", "td", "th", "thead", "tr", "ul",
    }
    PASS_TAGS = {"a", "b", "em", "i", "strong", "sub", "sup"}
    HEADING_TAGS = {f"h{level}" for level in range(1, 7)}
    STRUCTURE_TAGS = {"blockquote", "ol", "ul", "li"} | HEADING_TAGS

    def __init__(self, source_zip_path: str) -> None:
        super().__init__(convert_charrefs=False)
        self.source_zip_path = source_zip_path
        self.parts: list[str] = []
        self.skip_depth = 0
        self.open_tags: list[str] = []
        self.paragraph_open = False
        self.last_was_space = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = strip_namespace(tag.lower())
        attrs_dict = {strip_namespace(name.lower()): value or "" for name, value in attrs}
        if tag in {"script", "style", "head", "meta", "link", "title"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in self.STRUCTURE_TAGS:
            self.close_paragraph()
            self.parts.append(f"<{tag}>")
            self.open_tags.append(tag)
            self.last_was_space = False
            return
        if tag in self.BLOCK_TAGS:
            self.start_paragraph()
            return
        if tag == "br":
            self.start_paragraph()
            self.parts.append("<br />")
            self.last_was_space = False
            return
        if tag == "img":
            self.start_paragraph()
            src = normalize_resource_href(attrs_dict.get("src", ""), self.source_zip_path)
            if not src:
                return
            alt = html.escape(strip_html_tags(attrs_dict.get("alt", "")), quote=True)
            title = html.escape(strip_html_tags(attrs_dict.get("title", "")), quote=True)
            attr_text = f' src="{html.escape(src, quote=True)}"'
            if alt:
                attr_text += f' alt="{alt}"'
            if title:
                attr_text += f' title="{title}"'
            self.parts.append(f"<img{attr_text} />")
            self.last_was_space = False
            return
        if tag == "a":
            href = normalize_resource_href(attrs_dict.get("href", ""), self.source_zip_path)
            if href:
                self.start_paragraph()
                self.parts.append(f'<a href="{html.escape(href, quote=True)}">')
                self.open_tags.append("a")
            return
        if tag in self.PASS_TAGS:
            self.start_paragraph()
            self.parts.append(f"<{tag}>")
            self.open_tags.append(tag)
            self.last_was_space = False

    def handle_endtag(self, tag: str) -> None:
        tag = strip_namespace(tag.lower())
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if tag in self.STRUCTURE_TAGS or tag in self.PASS_TAGS:
            self.close_to_tag(tag)
            return
        if tag in self.BLOCK_TAGS:
            self.close_paragraph()

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        text = html.escape(html.unescape(data), quote=False)
        if not text:
            return
        if text.strip():
            if self.open_tags and self.open_tags[-1] in self.STRUCTURE_TAGS:
                self.parts.append(text)
                self.last_was_space = text[-1].isspace()
                return
            self.start_paragraph()
            self.parts.append(text)
            self.last_was_space = text[-1].isspace()
        elif self.paragraph_open and not self.last_was_space:
            self.parts.append(" ")
            self.last_was_space = True

    def handle_entityref(self, name: str) -> None:
        self.handle_data(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.handle_data(f"&#{name};")

    def start_paragraph(self) -> None:
        if not self.paragraph_open:
            self.parts.append("<p>")
            self.paragraph_open = True
            self.last_was_space = False

    def close_paragraph(self) -> None:
        if self.paragraph_open:
            self.close_inline_tags()
            self.parts.append("</p>\n")
            self.paragraph_open = False
            self.last_was_space = False

    def close_inline_tags(self) -> None:
        while self.open_tags and self.open_tags[-1] in self.PASS_TAGS:
            self.parts.append(f"</{self.open_tags.pop()}>")

    def close_to_tag(self, tag: str) -> None:
        if tag not in self.open_tags:
            return
        while self.open_tags:
            open_tag = self.open_tags.pop()
            self.parts.append(f"</{open_tag}>")
            if open_tag == tag:
                break
        if tag in self.STRUCTURE_TAGS:
            self.parts.append("\n")
            self.paragraph_open = False
            self.last_was_space = False

    def get_clean_body(self) -> str:
        self.close_paragraph()
        while self.open_tags:
            self.parts.append(f"</{self.open_tags.pop()}>")
        body = "".join(self.parts)
        body = re.sub(r"<p>\s*</p>\n?", "", body)
        body = re.sub(r"\n{3,}", "\n\n", body)
        return body.strip()


def clean_body_content(source: XhtmlResource) -> str:
    parser = CleanXhtmlParser(source.zip_path)
    parser.feed(extract_body(source.content))
    parser.close()
    return parser.get_clean_body()


def build_clean_xhtml(title: str, body: str) -> str:
    escaped_title = html.escape(title, quote=True)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        "<head>\n"
        f"  <title>{escaped_title}</title>\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def build_package_content(package_name: str, sources: list[XhtmlResource]) -> str:
    sections = []
    for source in sources:
        source_title = html.escape(source.title or posixpath.basename(source.href), quote=True)
        sections.append(
            f'<section data-source="{html.escape(source.zip_path, quote=True)}">\n'
            f"<h2>{source_title}</h2>\n"
            f"{clean_body_content(source)}\n"
            "</section>"
        )
    return build_clean_xhtml(package_name, "\n\n".join(sections))


def build_single_clean_content(source: XhtmlResource) -> str:
    title = source.title or posixpath.basename(source.href) or source.item_id
    body = (
        f'<section data-source="{html.escape(source.zip_path, quote=True)}">\n'
        f"{clean_body_content(source)}\n"
        "</section>"
    )
    return build_clean_xhtml(title, body)


def sanitize_filename(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip()
    return re.sub(r"\s+", " ", value) or "package"
