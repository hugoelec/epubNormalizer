from __future__ import annotations

import posixpath
import zipfile
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET

from models import EpubBook, TocEntry, XhtmlResource
from xhtml_tools import extract_xhtml_title, join_zip_path, normalize_zip_path, strip_namespace


XHTML_MEDIA_TYPES = {"application/xhtml+xml", "text/html"}


def child_text(root: ET.Element, names: Iterable[str]) -> str:
    wanted = set(names)
    for element in root.iter():
        if strip_namespace(element.tag) in wanted and element.text:
            return element.text.strip()
    return ""


def read_xml_from_zip(epub_zip: zipfile.ZipFile, zip_path: str) -> ET.Element:
    with epub_zip.open(zip_path) as file:
        return ET.fromstring(file.read())


def read_text_from_zip(epub_zip: zipfile.ZipFile, zip_path: str) -> str:
    data = epub_zip.read(zip_path)
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp950", "big5"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def split_toc_src(base_dir: str, src: str) -> tuple[str, str]:
    path, _separator, fragment = src.partition("#")
    return join_zip_path(base_dir, path), fragment


def parse_epub(epub_path: Path) -> EpubBook:
    with zipfile.ZipFile(epub_path) as epub_zip:
        container = read_xml_from_zip(epub_zip, "META-INF/container.xml")
        rootfile = next(
            (
                element.attrib.get("full-path", "")
                for element in container.iter()
                if strip_namespace(element.tag) == "rootfile"
            ),
            "",
        )
        if not rootfile:
            raise ValueError("Cannot find package.opf in META-INF/container.xml.")

        opf_path = normalize_zip_path(rootfile)
        opf_dir = posixpath.dirname(opf_path)
        opf = read_xml_from_zip(epub_zip, opf_path)
        book = EpubBook(
            file_path=epub_path,
            opf_path=opf_path,
            opf_dir=opf_dir,
            title=child_text(opf, ("title",)),
        )

        manifest: dict[str, dict[str, str]] = {}
        spine_order: list[str] = []
        ncx_href = ""
        nav_href = ""

        for element in opf.iter():
            name = strip_namespace(element.tag)
            if name == "item":
                item_id = element.attrib.get("id", "")
                href = element.attrib.get("href", "")
                media_type = element.attrib.get("media-type", "")
                properties = element.attrib.get("properties", "")
                if item_id and href:
                    manifest[item_id] = {
                        "href": href,
                        "media_type": media_type,
                        "properties": properties,
                    }
                    if media_type == "application/x-dtbncx+xml":
                        ncx_href = href
                    if "nav" in properties.split():
                        nav_href = href
            elif name == "itemref":
                idref = element.attrib.get("idref", "")
                if idref:
                    spine_order.append(idref)

        toc_titles: dict[str, str] = {}
        if ncx_href:
            ncx_path = join_zip_path(opf_dir, ncx_href)
            toc_titles.update(parse_ncx_titles(epub_zip, ncx_path, book))
        if nav_href:
            nav_path = join_zip_path(opf_dir, nav_href)
            toc_titles.update(parse_nav_titles(epub_zip, nav_path, book))

        spine_index_by_id = {item_id: index for index, item_id in enumerate(spine_order)}
        for item_id, item in manifest.items():
            href = item["href"]
            media_type = item["media_type"]
            extension = posixpath.splitext(href.split("#", 1)[0].lower())[1]
            if media_type not in XHTML_MEDIA_TYPES and extension not in {".xhtml", ".html", ".htm"}:
                continue

            zip_path = join_zip_path(opf_dir, href)
            try:
                content = read_text_from_zip(epub_zip, zip_path)
            except KeyError:
                content = ""

            title = toc_titles.get(zip_path) or extract_xhtml_title(content) or posixpath.basename(href)
            spine_index = spine_index_by_id.get(item_id)
            book.xhtml_items.append(
                XhtmlResource(
                    item_id=item_id,
                    href=href,
                    zip_path=zip_path,
                    title=title,
                    spine_index=spine_index,
                    in_spine=spine_index is not None,
                    content=content,
                )
            )

        book.xhtml_items.sort(key=lambda item: (item.spine_index is None, item.spine_index or 0, item.zip_path))
        return book


def parse_ncx_titles(epub_zip: zipfile.ZipFile, ncx_path: str, book: EpubBook) -> dict[str, str]:
    titles: dict[str, str] = {}
    try:
        root = read_xml_from_zip(epub_zip, ncx_path)
    except Exception:
        return titles

    ncx_dir = posixpath.dirname(ncx_path)
    for nav_point in root.iter():
        if strip_namespace(nav_point.tag) != "navPoint":
            continue
        label = ""
        src = ""
        for child in nav_point.iter():
            name = strip_namespace(child.tag)
            if name == "text" and child.text and not label:
                label = child.text.strip()
            elif name == "content" and not src:
                src = child.attrib.get("src", "")
        if label and src:
            target_path, fragment = split_toc_src(ncx_dir, src)
            book.toc_entries.append(TocEntry(label=label, src=src, target_path=target_path, fragment=fragment))
            titles.setdefault(target_path, label)
    return titles


def parse_nav_titles(epub_zip: zipfile.ZipFile, nav_path: str, book: EpubBook) -> dict[str, str]:
    titles: dict[str, str] = {}
    try:
        root = ET.fromstring(read_text_from_zip(epub_zip, nav_path).encode("utf-8"))
    except Exception:
        return titles

    nav_dir = posixpath.dirname(nav_path)
    for element in root.iter():
        if strip_namespace(element.tag) != "a":
            continue
        href = element.attrib.get("href", "")
        label = "".join(element.itertext()).strip()
        if href and label:
            target_path, fragment = split_toc_src(nav_dir, href)
            book.toc_entries.append(TocEntry(label=label, src=href, target_path=target_path, fragment=fragment))
            titles.setdefault(target_path, label)
    return titles
