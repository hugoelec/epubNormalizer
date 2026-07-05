from __future__ import annotations

import html
import posixpath
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from models import EpubBook, OutputPackage
from xhtml_tools import normalize_zip_path, sanitize_filename


IMAGE_MEDIA_TYPES = {
    ".avif": "image/avif",
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


IMG_SRC_PATTERN = re.compile(r"""(?is)<img\b[^>]*\bsrc\s*=\s*(['"])(.*?)\1""")


def export_epub(book: EpubBook, packages: list[OutputPackage], output_path: Path) -> None:
    xhtml_entries = build_xhtml_entries(packages)
    image_paths = merge_image_paths(
        canonicalize_image_paths(book.file_path, collect_image_paths(packages)),
        collect_source_image_paths(book.file_path),
    )
    identifier = f"urn:uuid:{uuid.uuid4()}"
    title = book.title or book.file_path.stem

    with zipfile.ZipFile(output_path, "w") as output_zip:
        mimetype_info = zipfile.ZipInfo("mimetype")
        mimetype_info.compress_type = zipfile.ZIP_STORED
        output_zip.writestr(mimetype_info, "application/epub+zip")

        output_zip.writestr("META-INF/container.xml", build_container_xml(), zipfile.ZIP_DEFLATED)
        output_zip.writestr("content.opf", build_opf(title, identifier, xhtml_entries, image_paths), zipfile.ZIP_DEFLATED)
        output_zip.writestr("nav.xhtml", build_nav_xhtml(title, xhtml_entries), zipfile.ZIP_DEFLATED)
        output_zip.writestr("toc.ncx", build_toc_ncx(title, identifier, xhtml_entries), zipfile.ZIP_DEFLATED)

        for _item_id, href, package in xhtml_entries:
            output_zip.writestr(href, package.content, zipfile.ZIP_DEFLATED)

        copy_images(book.file_path, output_zip, image_paths)


def build_xhtml_entries(packages: list[OutputPackage]) -> list[tuple[str, str, OutputPackage]]:
    used_names: set[str] = set()
    entries = []
    for index, package in enumerate(packages, start=1):
        filename = unique_xhtml_name(package.name, used_names)
        entries.append((f"xhtml_{index}", filename, package))
    return entries


def unique_xhtml_name(raw_name: str, used_names: set[str]) -> str:
    filename = sanitize_filename(raw_name or "package")
    if not filename.lower().endswith((".xhtml", ".html", ".htm")):
        filename = f"{filename}.xhtml"

    stem = filename.rsplit(".", 1)[0]
    suffix = f".{filename.rsplit('.', 1)[1]}"
    candidate = filename
    counter = 2
    while candidate.lower() in used_names:
        candidate = f"{stem}-{counter}{suffix}"
        counter += 1
    used_names.add(candidate.lower())
    return candidate


def collect_image_paths(packages: list[OutputPackage]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for package in packages:
        for match in IMG_SRC_PATTERN.finditer(package.content):
            path = clean_asset_path(match.group(2))
            if not path or path.lower() in seen:
                continue
            if posixpath.splitext(path)[1].lower() not in IMAGE_MEDIA_TYPES:
                continue
            seen.add(path.lower())
            paths.append(path)
    return paths


def collect_source_image_paths(source_epub: Path) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    with zipfile.ZipFile(source_epub) as source_zip:
        for name in source_zip.namelist():
            path = normalize_zip_path(name)
            if path.endswith("/") or path.lower() in seen:
                continue
            if posixpath.splitext(path)[1].lower() not in IMAGE_MEDIA_TYPES:
                continue
            seen.add(path.lower())
            paths.append(path)
    return paths


def merge_image_paths(*groups: list[str]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for path in group:
            key = path.lower()
            if key in seen:
                continue
            seen.add(key)
            paths.append(path)
    return paths


def canonicalize_image_paths(source_epub: Path, image_paths: list[str]) -> list[str]:
    if not image_paths:
        return []

    paths: list[str] = []
    with zipfile.ZipFile(source_epub) as source_zip:
        source_names = {normalize_zip_path(name).lower(): normalize_zip_path(name) for name in source_zip.namelist()}
        for image_path in image_paths:
            canonical = source_names.get(image_path.lower()) or source_names.get(normalize_zip_path(unquote(image_path)).lower())
            paths.append(canonical or image_path)
    return paths


def clean_asset_path(src: str) -> str:
    src = html.unescape(src).strip()
    if not src or src.startswith("#"):
        return ""
    lowered = src.lower()
    if lowered.startswith(("data:", "http://", "https://", "mailto:", "tel:")):
        return ""
    src = src.split("#", 1)[0].split("?", 1)[0]
    path = normalize_zip_path(src.lstrip("/"))
    if path in ("", ".") or path.startswith("../") or "/../" in path:
        return ""
    return path


def copy_images(source_epub: Path, output_zip: zipfile.ZipFile, image_paths: list[str]) -> None:
    if not image_paths:
        return

    with zipfile.ZipFile(source_epub) as source_zip:
        source_names = {normalize_zip_path(name).lower(): name for name in source_zip.namelist()}
        for image_path in image_paths:
            source_name = source_names.get(image_path.lower()) or source_names.get(normalize_zip_path(unquote(image_path)).lower())
            if not source_name:
                continue
            output_zip.writestr(normalize_zip_path(source_name), source_zip.read(source_name), zipfile.ZIP_DEFLATED)


def build_container_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def build_opf(
    title: str,
    identifier: str,
    xhtml_entries: list[tuple[str, str, OutputPackage]],
    image_paths: list[str],
) -> str:
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_items = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="toc" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    for item_id, href, _package in xhtml_entries:
        manifest_items.append(f'<item id="{item_id}" href="{xml_attr(href)}" media-type="application/xhtml+xml"/>')
    for index, image_path in enumerate(image_paths, start=1):
        media_type = IMAGE_MEDIA_TYPES.get(posixpath.splitext(image_path)[1].lower(), "application/octet-stream")
        manifest_items.append(f'<item id="image_{index}" href="{xml_attr(image_path)}" media-type="{media_type}"/>')

    spine_items = [f'<itemref idref="{item_id}"/>' for item_id, _href, _package in xhtml_entries]

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">{xml_text(identifier)}</dc:identifier>
    <dc:title>{xml_text(title)}</dc:title>
    <dc:language>und</dc:language>
    <meta property="dcterms:modified">{modified}</meta>
  </metadata>
  <manifest>
    {chr(10).join(manifest_items)}
  </manifest>
  <spine toc="toc">
    {chr(10).join(spine_items)}
  </spine>
</package>
"""


def build_nav_xhtml(title: str, xhtml_entries: list[tuple[str, str, OutputPackage]]) -> str:
    links = "\n".join(
        f'      <li><a href="{xml_attr(href)}">{xml_text(package.name)}</a></li>'
        for _item_id, href, package in xhtml_entries
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head>
  <title>{xml_text(title)}</title>
</head>
<body>
  <nav epub:type="toc" id="toc">
    <h1>{xml_text(title)}</h1>
    <ol>
{links}
    </ol>
  </nav>
</body>
</html>
"""


def build_toc_ncx(title: str, identifier: str, xhtml_entries: list[tuple[str, str, OutputPackage]]) -> str:
    nav_points = []
    for play_order, (_item_id, href, package) in enumerate(xhtml_entries, start=1):
        nav_points.append(
            f"""    <navPoint id="navPoint-{play_order}" playOrder="{play_order}">
      <navLabel><text>{xml_text(package.name)}</text></navLabel>
      <content src="{xml_attr(href)}"/>
    </navPoint>"""
        )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{xml_attr(identifier)}"/>
    <meta name="dtb:depth" content="1"/>
    <meta name="dtb:totalPageCount" content="0"/>
    <meta name="dtb:maxPageNumber" content="0"/>
  </head>
  <docTitle><text>{xml_text(title)}</text></docTitle>
  <navMap>
{chr(10).join(nav_points)}
  </navMap>
</ncx>
"""


def xml_text(value: str) -> str:
    return html.escape(value, quote=False)


def xml_attr(value: str) -> str:
    return html.escape(value, quote=True)
