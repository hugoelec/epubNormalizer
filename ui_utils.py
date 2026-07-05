from __future__ import annotations

import traceback
import tkinter as tk
from pathlib import Path


HORIZONTAL_WHEEL_UNITS = 5


def bind_horizontal_wheel(widget: tk.Widget) -> None:
    def safe_bind(sequence: str, handler) -> None:
        try:
            widget.bind(sequence, handler)
        except tk.TclError:
            pass

    def on_shift_mousewheel(event: tk.Event) -> str:
        if event.delta:
            steps = -int(event.delta / 120) * HORIZONTAL_WHEEL_UNITS
            if steps == 0:
                steps = -HORIZONTAL_WHEEL_UNITS if event.delta > 0 else HORIZONTAL_WHEEL_UNITS
            widget.xview_scroll(steps, "units")
        return "break"

    def on_horizontal_left(_event: tk.Event) -> str:
        widget.xview_scroll(-HORIZONTAL_WHEEL_UNITS, "units")
        return "break"

    def on_horizontal_right(_event: tk.Event) -> str:
        widget.xview_scroll(HORIZONTAL_WHEEL_UNITS, "units")
        return "break"

    safe_bind("<Shift-MouseWheel>", on_shift_mousewheel)
    safe_bind("<Button-6>", on_horizontal_left)
    safe_bind("<Button-7>", on_horizontal_right)


def write_error_log(log_path: Path, exc_type, exc_value, exc_traceback) -> None:
    log_path.write_text("".join(traceback.format_exception(exc_type, exc_value, exc_traceback)), encoding="utf-8")
