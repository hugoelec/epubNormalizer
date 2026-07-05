from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class XhtmlResource:
    item_id: str
    href: str
    zip_path: str
    title: str
    spine_index: int | None
    in_spine: bool
    content: str


@dataclass
class TocEntry:
    label: str
    src: str
    target_path: str
    fragment: str = ""


@dataclass
class OutputPackage:
    name: str
    sources: list[XhtmlResource]
    content: str


@dataclass
class EpubBook:
    file_path: Path
    opf_path: str
    opf_dir: str
    title: str = ""
    xhtml_items: list[XhtmlResource] = field(default_factory=list)
    toc_entries: list[TocEntry] = field(default_factory=list)
