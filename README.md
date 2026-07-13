# epubNormalizer

epubNormalizer is a small desktop tool for reorganizing EPUB chapter XHTML files and exporting a cleaner EPUB package.

It is built with Python and Tkinter. Drag-and-drop file opening uses `tkinterdnd2`.

## What It Does

- Opens an `.epub` file from the menu or by dragging it into the window, then reads its OPF package metadata.
- Lists XHTML/HTML resources in spine order.
- Reads NCX/nav table-of-contents entries when available.
- Lets you select one or more XHTML or TOC entries.
- Packages selected entries into new XHTML output files.
- Cleans chapter body content into simpler XHTML.
- Preserves and copies image assets used by the source EPUB.
- Exports the selected output packages as a new EPUB.

## Requirements

- Python 3.10 or newer recommended
- Tkinter, included with most standard Python installs
- `tkinterdnd2`, used for drag-and-drop file opening

Install dependencies with:

```bash
pip install -r requirements.txt
```

## Run

```bash
python app.py
```

On Windows, you can also run:

```bash
py app.py
```

## Basic Workflow

1. Open the app.
2. Choose `File > Open EPUB...`, or drag an `.epub` file into the app window.
3. Review the `XHTML` tab for source chapter files.
4. Review the `TOC` tab for table-of-contents entries and anchor-based slices.
5. Check the items you want to export.
6. Enter a package name, or use `Use title`.
7. Click `=> Package` to merge selected items into one output XHTML.
8. Click `As it is =>` to export selected/current items as separate cleaned XHTML files.
9. Review generated packages in the `Output` pane.
10. Choose `File > Export EPUB...` to save a new EPUB.

## Screenshots

### Load and Review Source XHTML

![Open EPUB and review XHTML list](img/exp1.jpg)

### Select TOC Anchors or XHTML Files

![Select TOC anchors or source files](img/exp2.jpg)

### Build Output Packages

![Build output packages from selected chapters](img/exp3.jpg)

### Export Normalized EPUB

![Export normalized EPUB from output packages](img/exp4.jpg)

## Interface Notes

- `XHTML` shows the actual content files found in the EPUB.
- `TOC` shows navigation entries from NCX/nav data when available.
- `In Preview` shows readable text extracted from the source selection.
- `Out Preview` shows readable text extracted from generated package output.
- `Use orig name` keeps the original source filename when using `As it is =>`.
- Column widths are saved locally in `app_settings.json`.
- Runtime errors are written to `app_error.log`.

## Project Structure

```text
app.py           Tkinter UI and application workflow
epub_reader.py   EPUB parsing, OPF manifest/spine, NCX/nav reading
epub_writer.py   EPUB export, OPF/nav/NCX generation, image copying
models.py        Shared dataclasses
ui_utils.py      UI helpers and error logging
xhtml_tools.py   XHTML cleanup, preview text, filename/path helpers
```

## Current Scope

This tool focuses on practical EPUB restructuring rather than full EPUB editing. It preserves selected chapter content and images, then writes a new EPUB with generated OPF, nav, and NCX files.

It does not aim to preserve every original metadata field, stylesheet, script, or publisher-specific EPUB feature.

## License

Copyright (C) 2026 hugoelec

This project is licensed under the GNU General Public License v3.0. See [LICENSE](LICENSE) for details.
