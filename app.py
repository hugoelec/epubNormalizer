from __future__ import annotations

import json
import posixpath
import sys
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import unquote, urlparse

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:
    DND_FILES = None
    TkinterDnD = None

from epub_reader import parse_epub
from epub_writer import export_epub
from models import EpubBook, OutputPackage, TocEntry, XhtmlResource
from ui_utils import bind_horizontal_wheel, write_error_log
from xhtml_tools import (
    build_package_content,
    build_single_clean_content,
    extract_body,
    html_to_preview_text,
    sanitize_filename,
    slice_body_by_anchors,
    text_char_count,
)


SETTINGS_FILE = "app_settings.json"
BaseTk = TkinterDnD.Tk if TkinterDnD else tk.Tk


class HtmlPreview:
    def __init__(self, parent: tk.Widget) -> None:
        self.frame = ttk.Frame(parent)
        self.text_widget = tk.Text(self.frame, wrap=tk.WORD)
        self.text_widget.configure(state=tk.DISABLED)
        yscroll = ttk.Scrollbar(self.frame, orient=tk.VERTICAL, command=self.text_widget.yview)
        xscroll = ttk.Scrollbar(self.frame, orient=tk.HORIZONTAL, command=self.text_widget.xview)
        self.text_widget.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.text_widget.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        self.frame.rowconfigure(0, weight=1)
        self.frame.columnconfigure(0, weight=1)
        bind_horizontal_wheel(self.text_widget)

    def set_html(self, content: str) -> None:
        visible_text = html_to_preview_text(extract_body(content)) if content else ""
        self.text_widget.configure(state=tk.NORMAL)
        self.text_widget.delete("1.0", tk.END)
        self.text_widget.insert("1.0", visible_text)
        self.text_widget.configure(state=tk.DISABLED)


class EpubModifierApp(BaseTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("EPUB XHTML Modifier")
        self.geometry("1180x760")
        self.minsize(960, 620)
        self.settings_path = Path(__file__).with_name(SETTINGS_FILE)
        self.error_log_path = Path(__file__).with_name("app_error.log")
        self.settings = self.load_settings()
        self.clear_stale_error_log()
        self.report_callback_exception = self.on_callback_exception

        self.book: EpubBook | None = None
        self.xhtml_by_iid: dict[str, XhtmlResource] = {}
        self.toc_by_iid: dict[str, TocEntry] = {}
        self.checked_iids: set[str] = set()
        self.checked_toc_iids: set[str] = set()
        self.last_checked_iid: str | None = None
        self.last_checked_toc_iid: str | None = None
        self.suppress_xhtml_anchor_update = False
        self.suppress_toc_anchor_update = False
        self.output_packages: list[OutputPackage] = []
        self.package_name = tk.StringVar()
        self.use_original_name = tk.BooleanVar(value=False)
        self.status_text = tk.StringVar(value=self.initial_status_text())

        self.create_menu()
        self.create_toolbar()
        self.create_main_area()
        self.create_status_bar()
        self.setup_drag_and_drop()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def initial_status_text(self) -> str:
        if DND_FILES is None:
            return "Status: Open an EPUB file to begin."
        return "Status: Open an EPUB file or drag one into the window to begin."

    def create_menu(self) -> None:
        menu_bar = tk.Menu(self)
        file_menu = tk.Menu(menu_bar, tearoff=False)
        file_menu.add_command(label="Open EPUB...", accelerator="Ctrl+O", command=self.open_epub)
        file_menu.add_command(label="Export EPUB...", accelerator="Ctrl+S", command=self.export_epub_file)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.on_close)
        menu_bar.add_cascade(label="File", menu=file_menu)

        help_menu = tk.Menu(menu_bar, tearoff=False)
        help_menu.add_command(label="About", command=self.show_about)
        menu_bar.add_cascade(label="Help", menu=help_menu)
        self.config(menu=menu_bar)
        self.bind("<Control-o>", lambda _event: self.open_epub())
        self.bind("<Control-s>", lambda _event: self.export_epub_file())

    def clear_stale_error_log(self) -> None:
        try:
            if self.error_log_path.exists():
                self.error_log_path.unlink()
        except OSError:
            pass

    def on_callback_exception(self, exc_type, exc_value, exc_traceback) -> None:
        write_error_log(self.error_log_path, exc_type, exc_value, exc_traceback)
        try:
            messagebox.showerror("EPUB XHTML Modifier error", f"See error log:\n{self.error_log_path}")
        except Exception:
            pass

    def create_toolbar(self) -> None:
        toolbar = ttk.Frame(self, padding=(8, 6))
        toolbar.pack(fill=tk.X)
        ttk.Button(toolbar, text="^ Use title", command=self.use_selected_title).pack(side=tk.LEFT)
        ttk.Label(toolbar, text="Package name:").pack(side=tk.LEFT, padx=(12, 4))
        ttk.Entry(toolbar, textvariable=self.package_name, width=38).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="=> Package", command=self.package_checked_items).pack(side=tk.LEFT, padx=(16, 0))
        ttk.Button(toolbar, text="As it is =>", command=self.package_checked_items_as_is).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Checkbutton(toolbar, text="Use orig name", variable=self.use_original_name).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(toolbar, text="Export EPUB", command=self.export_epub_file).pack(side=tk.RIGHT, padx=(8, 0))

    def create_main_area(self) -> None:
        paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        input_frame = ttk.Frame(paned, padding=(0, 0, 6, 0))
        output_frame = ttk.Frame(paned, padding=(6, 0, 0, 0))
        paned.add(input_frame, weight=1)
        paned.add(output_frame, weight=1)

        ttk.Label(input_frame, text="Input").pack(anchor=tk.W)
        self.input_tabs = ttk.Notebook(input_frame)
        self.input_tabs.pack(fill=tk.BOTH, expand=True)
        self.create_input_tabs()

        output_header = ttk.Frame(output_frame)
        output_header.pack(fill=tk.X)
        for column in range(3):
            output_header.columnconfigure(column, weight=1, uniform="output_header")
        ttk.Label(output_header, text="Output").grid(row=0, column=0, sticky=tk.W)
        ttk.Button(output_header, text="Delete", command=self.delete_selected_package).grid(row=0, column=1)

        self.output_tabs = ttk.Notebook(output_frame)
        self.output_tabs.pack(fill=tk.BOTH, expand=True)
        self.create_output_tabs()

    def create_input_tabs(self) -> None:
        xhtml_frame = ttk.Frame(self.input_tabs)
        self.xhtml_tree = ttk.Treeview(
            xhtml_frame,
            columns=("checked", "order", "title", "chars", "path"),
            show="headings",
            selectmode="browse",
        )
        for column, label, width in (
            ("checked", "", 48),
            ("order", "#", 56),
            ("title", "XHTML / Title", 260),
            ("chars", "Chars", 82),
            ("path", "ZIP path", 320),
        ):
            self.xhtml_tree.heading(column, text=label)
            self.xhtml_tree.column(
                column,
                width=self.get_column_width("xhtml_tree", column, width),
                anchor=tk.CENTER if column in {"checked", "order", "chars"} else tk.W,
            )
        self.xhtml_tree.column("checked", stretch=False)
        self.xhtml_tree.column("order", stretch=False)
        self.xhtml_tree.column("chars", stretch=False)
        self.xhtml_tree.bind("<Button-1>", self.on_xhtml_click)
        self.xhtml_tree.bind("<space>", self.on_xhtml_space)
        self.xhtml_tree.bind("<Shift-Up>", lambda _event: self.extend_xhtml_keyboard_selection(-1))
        self.xhtml_tree.bind("<Shift-Down>", lambda _event: self.extend_xhtml_keyboard_selection(1))
        self.xhtml_tree.bind("<<TreeviewSelect>>", self.on_xhtml_select)
        self.add_scrollbars(xhtml_frame, self.xhtml_tree)
        self.input_tabs.add(xhtml_frame, text="XHTML")

        toc_frame = ttk.Frame(self.input_tabs)
        self.toc_tree = ttk.Treeview(
            toc_frame,
            columns=("checked", "order", "label", "target", "anchor", "chars"),
            show="headings",
            selectmode="browse",
        )
        for column, label, width in (
            ("checked", "", 48),
            ("order", "#", 56),
            ("label", "NCX / TOC Title", 260),
            ("target", "Target XHTML", 320),
            ("anchor", "Anchor", 180),
            ("chars", "Chars", 82),
        ):
            self.toc_tree.heading(column, text=label)
            self.toc_tree.column(
                column,
                width=self.get_column_width("toc_tree", column, width),
                anchor=tk.CENTER if column in {"checked", "order", "chars"} else tk.W,
            )
        self.toc_tree.column("checked", stretch=False)
        self.toc_tree.column("order", stretch=False)
        self.toc_tree.column("chars", stretch=False)
        self.toc_tree.bind("<Button-1>", self.on_toc_click)
        self.toc_tree.bind("<space>", self.on_toc_space)
        self.toc_tree.bind("<Shift-Up>", lambda _event: self.extend_toc_keyboard_selection(-1))
        self.toc_tree.bind("<Shift-Down>", lambda _event: self.extend_toc_keyboard_selection(1))
        self.toc_tree.bind("<<TreeviewSelect>>", self.on_toc_select)
        self.add_scrollbars(toc_frame, self.toc_tree)
        self.input_tabs.add(toc_frame, text="TOC")

        info_frame = ttk.Frame(self.input_tabs)
        self.info_text = tk.Text(info_frame, wrap=tk.WORD, height=8)
        self.info_text.configure(state=tk.DISABLED)
        self.add_scrollbars(info_frame, self.info_text)
        self.input_tabs.add(info_frame, text="Info")

        self.out_preview = HtmlPreview(self.input_tabs)
        self.input_tabs.add(self.out_preview.frame, text="Out Preview")

    def create_output_tabs(self) -> None:
        self.package_frame = ttk.Frame(self.output_tabs)
        self.package_tree = ttk.Treeview(
            self.package_frame,
            columns=("order", "name", "count", "chars", "sources"),
            show="headings",
            selectmode="browse",
        )
        for column, label, width in (
            ("order", "#", 56),
            ("name", "Package XHTML", 240),
            ("count", "Items", 72),
            ("chars", "Chars", 82),
            ("sources", "Sources", 360),
        ):
            self.package_tree.heading(column, text=label)
            self.package_tree.column(
                column,
                width=self.get_column_width("package_tree", column, width),
                anchor=tk.CENTER if column in {"order", "count", "chars"} else tk.W,
            )
        self.package_tree.column("order", stretch=False)
        self.package_tree.column("count", stretch=False)
        self.package_tree.column("chars", stretch=False)
        self.package_tree.bind("<<TreeviewSelect>>", self.on_package_select)
        self.add_scrollbars(self.package_frame, self.package_tree)
        self.output_tabs.add(self.package_frame, text="Packages")

        self.in_preview = HtmlPreview(self.output_tabs)
        self.output_tabs.add(self.in_preview.frame, text="In Preview")

    def add_scrollbars(self, frame: ttk.Frame, widget: tk.Widget) -> None:
        yscroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=widget.yview)
        xscroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=widget.xview)
        widget.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        widget.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        bind_horizontal_wheel(widget)

    def create_status_bar(self) -> None:
        ttk.Label(self, textvariable=self.status_text, anchor=tk.W, padding=(8, 4)).pack(fill=tk.X, side=tk.BOTTOM)

    def setup_drag_and_drop(self) -> None:
        if DND_FILES is None:
            return

        widgets = (
            self,
            self.input_tabs,
            self.output_tabs,
            self.xhtml_tree,
            self.toc_tree,
            self.package_tree,
        )
        for widget in widgets:
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self.on_file_drop)
            except (AttributeError, tk.TclError):
                pass

    def open_epub(self) -> None:
        path = filedialog.askopenfilename(
            title="Open EPUB",
            filetypes=(("EPUB files", "*.epub"), ("All files", "*.*")),
        )
        if not path:
            return
        self.load_epub_path(Path(path))

    def on_file_drop(self, event: tk.Event) -> str:
        dropped_paths = [self.dropped_path_to_path(path) for path in self.tk.splitlist(event.data)]
        epub_paths = [path for path in dropped_paths if path.suffix.lower() == ".epub"]
        if not epub_paths:
            messagebox.showinfo("Open EPUB", "Drop an .epub file to open it.")
            return "break"

        self.load_epub_path(epub_paths[0])
        return "break"

    def dropped_path_to_path(self, raw_path: str) -> Path:
        if raw_path.startswith("file://"):
            parsed = urlparse(raw_path)
            path = unquote(parsed.path)
            if sys.platform.startswith("win") and path.startswith("/") and len(path) > 2 and path[2] == ":":
                path = path[1:]
            return Path(path)
        return Path(raw_path)

    def load_epub_path(self, path: Path) -> None:
        if path.suffix.lower() != ".epub":
            messagebox.showinfo("Open EPUB", "Choose an .epub file.")
            return
        if not path.is_file():
            messagebox.showerror("Open EPUB failed", f"File not found:\n{path}")
            return
        try:
            self.book = parse_epub(path)
        except Exception as exc:
            messagebox.showerror("Open EPUB failed", str(exc))
            return

        self.checked_iids.clear()
        self.checked_toc_iids.clear()
        self.last_checked_iid = None
        self.last_checked_toc_iid = None
        self.output_packages.clear()
        self.package_name.set("")
        self.use_original_name.set(False)
        self.populate_input()
        self.populate_output()
        self.set_in_preview("")
        self.set_out_preview("")
        self.update_status()

    def export_epub_file(self) -> None:
        if not self.book:
            messagebox.showinfo("Export EPUB", "Open an EPUB file first.")
            return
        if not self.output_packages:
            messagebox.showinfo("Export EPUB", "Create one or more output packages first.")
            return

        default_name = f"{self.book.file_path.stem}-norm.epub"
        output_path = filedialog.asksaveasfilename(
            title="Export EPUB",
            initialfile=default_name,
            defaultextension=".epub",
            filetypes=(("EPUB files", "*.epub"), ("All files", "*.*")),
        )
        if not output_path:
            return

        try:
            export_epub(self.book, self.output_packages, Path(output_path))
        except Exception as exc:
            messagebox.showerror("Export EPUB failed", str(exc))
            return

        self.status_text.set(f"Status: exported {len(self.output_packages)} packages to {output_path}")
        messagebox.showinfo("Export EPUB", f"Saved:\n{output_path}")

    def populate_input(self) -> None:
        self.xhtml_tree.delete(*self.xhtml_tree.get_children())
        self.toc_tree.delete(*self.toc_tree.get_children())
        self.xhtml_by_iid.clear()
        self.toc_by_iid.clear()
        self.last_checked_iid = None
        self.last_checked_toc_iid = None
        if not self.book:
            return

        for display_index, item in enumerate(self.book.xhtml_items, start=1):
            order = str(item.spine_index + 1) if item.spine_index is not None else "-"
            iid = f"xhtml-{display_index}"
            self.xhtml_by_iid[iid] = item
            self.xhtml_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=("[ ]", order, f"{display_index:04d} {item.title}", text_char_count(item.content), item.zip_path),
            )

        for display_index, entry in enumerate(self.book.toc_entries, start=1):
            iid = f"toc-{display_index}"
            self.toc_by_iid[iid] = entry
            resource = self.toc_iid_to_resource(iid)
            chars = text_char_count(resource.content) if resource else ""
            self.toc_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=("[ ]", display_index, entry.label, entry.target_path, entry.fragment, chars),
            )

        info = [
            f"EPUB: {self.book.file_path}",
            f"OPF: {self.book.opf_path}",
            f"Book title: {self.book.title or '(none)'}",
            f"XHTML count: {len(self.book.xhtml_items)}",
            f"TOC entries: {len(self.book.toc_entries)}",
            "",
            "NCX/nav is the table of contents. XHTML files are the real chapter content.",
            "Packaging uses the XHTML tab; TOC is shown for title checking.",
            "Chars counts visible text after HTML tags are removed.",
        ]
        self.set_text(self.info_text, "\n".join(info))

    def populate_output(self) -> None:
        self.package_tree.delete(*self.package_tree.get_children())
        for index, package in enumerate(self.output_packages, start=1):
            sources = ", ".join(source.title for source in package.sources)
            self.package_tree.insert(
                "",
                tk.END,
                iid=f"package-{index - 1}",
                values=(f"{index:04d}", package.name, len(package.sources), text_char_count(package.content), sources),
            )
        self.update_status()

    def on_xhtml_click(self, event: tk.Event) -> str | None:
        iid = self.xhtml_tree.identify_row(event.y)
        if not iid:
            return None

        is_cell = self.xhtml_tree.identify_region(event.x, event.y) == "cell"
        is_checkbox = self.xhtml_tree.identify_column(event.x) == "#1"
        is_shift = bool(event.state & 0x0001)

        if is_cell and is_shift:
            self.check_xhtml_range(iid)
            self.xhtml_tree.selection_set(iid)
            self.preview_xhtml_iid(iid)
            return "break"

        if is_cell and is_checkbox:
            self.toggle_xhtml_check(iid)
            return "break"
        return None

    def toggle_xhtml_check(self, iid: str) -> None:
        checked = iid not in self.checked_iids
        self.set_xhtml_checked(iid, checked)
        self.last_checked_iid = iid
        self.update_status()

    def on_xhtml_space(self, _event: tk.Event) -> str:
        iid = self.current_xhtml_iid()
        if iid:
            self.toggle_xhtml_check(iid)
        return "break"

    def current_xhtml_iid(self) -> str:
        focused = self.xhtml_tree.focus()
        if focused:
            return focused
        selected = self.xhtml_tree.selection()
        return selected[0] if selected else ""

    def extend_xhtml_keyboard_selection(self, direction: int) -> str:
        children = list(self.xhtml_tree.get_children())
        if not children:
            return "break"

        current = self.current_xhtml_iid()
        if current not in children:
            current = children[0]

        current_index = children.index(current)
        next_index = max(0, min(len(children) - 1, current_index + direction))
        next_iid = children[next_index]

        if self.last_checked_iid not in children:
            self.last_checked_iid = current

        self.check_xhtml_range(next_iid, keep_anchor=True)
        self.xhtml_tree.focus(next_iid)
        self.suppress_xhtml_anchor_update = True
        try:
            self.xhtml_tree.selection_set(next_iid)
        finally:
            self.suppress_xhtml_anchor_update = False
        self.xhtml_tree.see(next_iid)
        self.preview_xhtml_iid(next_iid)
        return "break"

    def check_xhtml_range(self, iid: str, keep_anchor: bool = False) -> None:
        children = list(self.xhtml_tree.get_children())
        if self.last_checked_iid not in children:
            self.set_xhtml_checked(iid, True)
            if not keep_anchor:
                self.last_checked_iid = iid
            self.update_status()
            return

        start = children.index(self.last_checked_iid)
        end = children.index(iid)
        if start > end:
            start, end = end, start
        for child_iid in children[start : end + 1]:
            self.set_xhtml_checked(child_iid, True)
        if not keep_anchor:
            self.last_checked_iid = iid
        self.update_status()

    def set_xhtml_checked(self, iid: str, checked: bool) -> None:
        values = list(self.xhtml_tree.item(iid, "values"))
        if not values:
            return
        if checked:
            self.checked_iids.add(iid)
            values[0] = "[x]"
        else:
            self.checked_iids.discard(iid)
            values[0] = "[ ]"
        self.xhtml_tree.item(iid, values=values)

    def on_toc_click(self, event: tk.Event) -> str | None:
        iid = self.toc_tree.identify_row(event.y)
        if not iid:
            return None

        is_cell = self.toc_tree.identify_region(event.x, event.y) == "cell"
        is_checkbox = self.toc_tree.identify_column(event.x) == "#1"
        is_shift = bool(event.state & 0x0001)

        if is_cell and is_shift:
            self.check_toc_range(iid)
            self.toc_tree.selection_set(iid)
            self.preview_toc_iid(iid)
            return "break"

        if is_cell and is_checkbox:
            self.toggle_toc_check(iid)
            return "break"
        return None

    def toggle_toc_check(self, iid: str) -> None:
        checked = iid not in self.checked_toc_iids
        self.set_toc_checked(iid, checked)
        self.last_checked_toc_iid = iid
        self.update_status()

    def on_toc_space(self, _event: tk.Event) -> str:
        iid = self.current_toc_iid()
        if iid:
            self.toggle_toc_check(iid)
        return "break"

    def current_toc_iid(self) -> str:
        focused = self.toc_tree.focus()
        if focused:
            return focused
        selected = self.toc_tree.selection()
        return selected[0] if selected else ""

    def extend_toc_keyboard_selection(self, direction: int) -> str:
        children = list(self.toc_tree.get_children())
        if not children:
            return "break"

        current = self.current_toc_iid()
        if current not in children:
            current = children[0]

        current_index = children.index(current)
        next_index = max(0, min(len(children) - 1, current_index + direction))
        next_iid = children[next_index]

        if self.last_checked_toc_iid not in children:
            self.last_checked_toc_iid = current

        self.check_toc_range(next_iid, keep_anchor=True)
        self.toc_tree.focus(next_iid)
        self.suppress_toc_anchor_update = True
        try:
            self.toc_tree.selection_set(next_iid)
        finally:
            self.suppress_toc_anchor_update = False
        self.toc_tree.see(next_iid)
        self.preview_toc_iid(next_iid)
        return "break"

    def check_toc_range(self, iid: str, keep_anchor: bool = False) -> None:
        children = list(self.toc_tree.get_children())
        if self.last_checked_toc_iid not in children:
            self.set_toc_checked(iid, True)
            if not keep_anchor:
                self.last_checked_toc_iid = iid
            self.update_status()
            return

        start = children.index(self.last_checked_toc_iid)
        end = children.index(iid)
        if start > end:
            start, end = end, start
        for child_iid in children[start : end + 1]:
            self.set_toc_checked(child_iid, True)
        if not keep_anchor:
            self.last_checked_toc_iid = iid
        self.update_status()

    def set_toc_checked(self, iid: str, checked: bool) -> None:
        values = list(self.toc_tree.item(iid, "values"))
        if not values:
            return
        if checked:
            self.checked_toc_iids.add(iid)
            values[0] = "[x]"
        else:
            self.checked_toc_iids.discard(iid)
            values[0] = "[ ]"
        self.toc_tree.item(iid, values=values)

    def on_xhtml_select(self, _event: tk.Event) -> None:
        selected = self.xhtml_tree.selection()
        if not selected:
            return
        if not self.suppress_xhtml_anchor_update:
            self.last_checked_iid = selected[0]
        self.preview_xhtml_iid(selected[0])

    def on_toc_select(self, _event: tk.Event) -> None:
        selected = self.toc_tree.selection()
        if not selected:
            return
        if not self.suppress_toc_anchor_update:
            self.last_checked_toc_iid = selected[0]
        self.preview_toc_iid(selected[0])

    def preview_xhtml_iid(self, iid: str) -> None:
        item = self.xhtml_by_iid.get(iid)
        if item:
            self.set_in_preview(item.content)
            self.output_tabs.select(self.in_preview.frame)

    def preview_toc_iid(self, iid: str) -> None:
        resource = self.toc_iid_to_resource(iid)
        if resource:
            self.set_in_preview(resource.content)
            self.output_tabs.select(self.in_preview.frame)

    def on_package_select(self, _event: tk.Event) -> None:
        package = self.get_selected_package()
        if package:
            self.set_out_preview(package.content)

    def use_selected_title(self) -> None:
        if self.active_input_tab() == "TOC":
            entry = self.current_toc_entry()
            if entry:
                self.package_name.set(sanitize_filename(entry.label))
                return
        else:
            selected = self.xhtml_tree.selection()
            if selected:
                item = self.xhtml_by_iid.get(selected[0])
                if item:
                    self.package_name.set(sanitize_filename(item.title))
                    return
        messagebox.showinfo("Use title", "Select one input item first.")

    def package_checked_items(self) -> None:
        selected_items = self.selected_toc_resources() if self.active_input_tab() == "TOC" else self.selected_xhtml_items()
        if not selected_items:
            messagebox.showinfo("Package", "Check one or more input items first.")
            return

        raw_name = self.package_name.get().strip() or selected_items[0].title or "package"
        name = sanitize_filename(raw_name)
        if not name.lower().endswith((".xhtml", ".html", ".htm")):
            name = f"{name}.xhtml"

        package = OutputPackage(name=name, sources=selected_items, content=build_package_content(name, selected_items))
        self.output_packages.append(package)
        self.clear_checked_items()
        self.populate_output()
        iid = f"package-{len(self.output_packages) - 1}"
        self.package_tree.selection_set(iid)
        self.package_tree.see(iid)
        self.set_out_preview(package.content)
        self.output_tabs.select(self.package_frame)

    def package_checked_items_as_is(self) -> None:
        selected_items = self.selected_toc_resources_or_current() if self.active_input_tab() == "TOC" else self.selected_xhtml_items_or_current()
        if not selected_items:
            messagebox.showinfo("As it is", "Select one input item first.")
            return

        start_index = len(self.output_packages)
        for item in selected_items:
            name = self.output_name_for_as_is(item)
            if not name.lower().endswith((".xhtml", ".html", ".htm")):
                name = f"{name}.xhtml"
            self.output_packages.append(OutputPackage(name=name, sources=[item], content=build_single_clean_content(item)))

        self.clear_checked_items()
        self.populate_output()
        iid = f"package-{start_index}"
        self.package_tree.selection_set(iid)
        self.package_tree.see(iid)
        self.set_out_preview(self.output_packages[start_index].content)
        self.output_tabs.select(self.package_frame)

    def output_name_for_as_is(self, item: XhtmlResource) -> str:
        if self.use_original_name.get():
            original_name = posixpath.basename(item.href.split("#", 1)[0] or item.zip_path)
            return sanitize_filename(original_name or item.item_id)
        return sanitize_filename(item.title or posixpath.basename(item.href) or item.item_id)

    def selected_xhtml_items(self) -> list[XhtmlResource]:
        return [
            self.xhtml_by_iid[iid]
            for iid in self.xhtml_tree.get_children()
            if iid in self.checked_iids and iid in self.xhtml_by_iid
        ]

    def selected_xhtml_items_or_current(self) -> list[XhtmlResource]:
        checked_items = self.selected_xhtml_items()
        if checked_items:
            return checked_items

        current = self.current_xhtml_iid()
        if current in self.xhtml_by_iid:
            return [self.xhtml_by_iid[current]]
        return []

    def selected_toc_resources(self) -> list[XhtmlResource]:
        return [
            resource
            for iid in self.toc_tree.get_children()
            if iid in self.checked_toc_iids
            for resource in [self.toc_iid_to_resource(iid)]
            if resource is not None
        ]

    def selected_toc_resources_or_current(self) -> list[XhtmlResource]:
        checked_items = self.selected_toc_resources()
        if checked_items:
            return checked_items

        current = self.current_toc_iid()
        resource = self.toc_iid_to_resource(current)
        return [resource] if resource else []

    def current_toc_entry(self) -> TocEntry | None:
        current = self.current_toc_iid()
        return self.toc_by_iid.get(current)

    def toc_iid_to_resource(self, iid: str) -> XhtmlResource | None:
        if not self.book:
            return None
        entry = self.toc_by_iid.get(iid)
        if not entry:
            return None
        source = self.xhtml_resource_by_path(entry.target_path)
        if not source:
            return None
        next_fragment = self.next_toc_fragment(entry)
        fragment_content = slice_body_by_anchors(source.content, entry.fragment, next_fragment)
        title = entry.label or source.title
        return XhtmlResource(
            item_id=f"toc-{iid}",
            href=entry.src,
            zip_path=source.zip_path,
            title=title,
            spine_index=source.spine_index,
            in_spine=source.in_spine,
            content=fragment_content,
        )

    def xhtml_resource_by_path(self, target_path: str) -> XhtmlResource | None:
        for item in self.xhtml_by_iid.values():
            if item.zip_path == target_path:
                return item
        return None

    def next_toc_fragment(self, entry: TocEntry) -> str:
        if not self.book:
            return ""
        try:
            index = self.book.toc_entries.index(entry)
        except ValueError:
            return ""
        for next_entry in self.book.toc_entries[index + 1 :]:
            if next_entry.target_path == entry.target_path:
                return next_entry.fragment
            if next_entry.target_path != entry.target_path:
                break
        return ""

    def active_input_tab(self) -> str:
        tab_id = self.input_tabs.select()
        return self.input_tabs.tab(tab_id, "text") if tab_id else ""

    def clear_checked_items(self) -> None:
        for iid in list(self.checked_iids):
            self.set_xhtml_checked(iid, False)
        self.checked_iids.clear()
        self.last_checked_iid = None
        for iid in list(self.checked_toc_iids):
            self.set_toc_checked(iid, False)
        self.checked_toc_iids.clear()
        self.last_checked_toc_iid = None

    def delete_selected_package(self) -> None:
        selected = self.package_tree.selection()
        if not selected:
            messagebox.showinfo("Delete", "Select one output package first.")
            return
        index = int(selected[0].split("-", 1)[1])
        if 0 <= index < len(self.output_packages):
            del self.output_packages[index]
            self.populate_output()
            if self.output_packages:
                next_index = min(index, len(self.output_packages) - 1)
                next_iid = f"package-{next_index}"
                self.package_tree.focus(next_iid)
                self.package_tree.selection_set(next_iid)
                self.package_tree.see(next_iid)
                self.set_out_preview(self.output_packages[next_index].content)
            else:
                self.set_out_preview("")

    def get_selected_package(self) -> OutputPackage | None:
        selected = self.package_tree.selection()
        if not selected:
            return None
        index = int(selected[0].split("-", 1)[1])
        return self.output_packages[index] if 0 <= index < len(self.output_packages) else None

    def set_in_preview(self, content: str) -> None:
        self.in_preview.set_html(content)

    def set_out_preview(self, content: str) -> None:
        self.out_preview.set_html(content)

    def set_text(self, text_widget: tk.Text, content: str) -> None:
        text_widget.configure(state=tk.NORMAL)
        text_widget.delete("1.0", tk.END)
        text_widget.insert("1.0", content)
        text_widget.configure(state=tk.DISABLED)

    def update_status(self) -> None:
        xhtml_count = len(self.book.xhtml_items) if self.book else 0
        toc_count = len(self.book.toc_entries) if self.book else 0
        self.status_text.set(
            f"Status: loaded {xhtml_count} XHTML / {toc_count} TOC; "
            f"selected {len(self.checked_iids)} XHTML / {len(self.checked_toc_iids)} TOC; "
            f"output {len(self.output_packages)} packages"
        )

    def show_about(self) -> None:
        messagebox.showinfo(
            "About",
            "EPUB XHTML Modifier\n\n"
            "Loads EPUB files, lists XHTML resources, packages selected XHTML into editable output items, "
            "previews input/output HTML, and exports the output package order as a new EPUB.",
        )

    def load_settings(self) -> dict:
        if not self.settings_path.exists():
            return {}
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def get_column_width(self, tree_name: str, column: str, default: int) -> int:
        try:
            width = int(self.settings.get("columns", {}).get(tree_name, {}).get(column, default))
        except (TypeError, ValueError):
            return default
        return max(24, min(width, 2000))

    def save_settings(self) -> None:
        columns = {
            "xhtml_tree": {
                column: int(self.xhtml_tree.column(column, "width"))
                for column in self.xhtml_tree["columns"]
            },
            "package_tree": {
                column: int(self.package_tree.column(column, "width"))
                for column in self.package_tree["columns"]
            },
            "toc_tree": {
                column: int(self.toc_tree.column(column, "width"))
                for column in self.toc_tree["columns"]
            },
        }
        self.settings["columns"] = columns
        self.settings_path.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")

    def on_close(self) -> None:
        try:
            self.save_settings()
        finally:
            self.destroy()


def main() -> None:
    app = EpubModifierApp()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_path = Path(__file__).with_name("app_error.log")
        write_error_log(log_path, *sys.exc_info())
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("EPUB XHTML Modifier crashed", f"See error log:\n{log_path}")
        except Exception:
            pass
        traceback.print_exc()
        sys.exit(1)
