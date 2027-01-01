"""
HEIC Image Converter — Desktop GUI Application.

Built with Python 3, Tkinter, Pillow, and pillow-heif.
Supports drag-and-drop (via tkinterdnd2 when installed), batch conversion to
JPG, PNG, and WEBP, custom output folders, quality control, EXIF orientation
handling, and full offline local processing on Windows 10 and Windows 11.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from converter import (
    DEFAULT_QUALITY,
    HEIF_IMPORT_ERROR,
    OUTPUT_FORMATS,
    SUPPORTED_INPUT_EXTENSIONS,
    ConversionResult,
    collect_heic_files,
    convert_batch,
    ensure_heif_support,
    format_file_size,
)

# Optional native drag-and-drop support
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAS_DND = True
except ImportError:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False


# ---------------------------------------------------------------------------
# Color Palette & Typography (Light Blue & White Modern Theme)
# ---------------------------------------------------------------------------
COLORS = {
    "bg_page": "#F4F7FB",
    "bg_card": "#FFFFFF",
    "border": "#D9E2EC",
    "border_strong": "#CBD5E1",
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "primary_pressed": "#1E40AF",
    "primary_disabled": "#93C5FD",
    "primary_soft": "#EFF6FF",
    "primary_soft_border": "#60A5FA",
    "drop_active_bg": "#DBEAFE",
    "drop_active_border": "#1D4ED8",
    "text_primary": "#0F172A",
    "text_secondary": "#475569",
    "text_muted": "#64748B",
    "success": "#15803D",
    "success_bg": "#DCFCE7",
    "error": "#B91C1C",
    "error_bg": "#FEE2E2",
    "warning": "#B45309",
    "row_alt": "#F8FAFC",
    "row_select": "#E0ECFF",
    "track": "#E2E8F0",
    "hover_secondary": "#F1F5F9",
    "danger_hover": "#FEF2F2",
    "danger_text": "#DC2626",
}

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "Helvetica"
APP_TITLE = "HEIC Image Converter"


def enable_windows_dpi_awareness() -> None:
    """Improve text and icon sharpness on Windows 10/11 High-DPI monitors."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def open_folder_in_explorer(folder_path: Path) -> bool:
    """Open a folder in the OS file manager."""
    target = folder_path.resolve()
    if not target.exists():
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
    except Exception:
        return False


def _create_app_icon(size: int = 64) -> ImageTk.PhotoImage:
    """Render a crisp blue rounded-square image icon using Pillow."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded blue background
    draw.rounded_rectangle(
        (0, 0, s - 1, s - 1),
        radius=int(s * 0.24),
        fill=COLORS["primary"],
    )

    # Simple stylized photo frame + mountain + sun
    pad = int(s * 0.2)
    draw.rounded_rectangle(
        (pad, pad + int(s * 0.04), s - pad, s - pad - int(s * 0.04)),
        radius=int(s * 0.08),
        outline="#FFFFFF",
        width=int(s * 0.065),
    )
    # Sun
    sun_r = int(s * 0.065)
    sun_cx, sun_cy = int(s * 0.37), int(s * 0.42)
    draw.ellipse(
        (sun_cx - sun_r, sun_cy - sun_r, sun_cx + sun_r, sun_cy + sun_r),
        fill="#BFDBFE",
    )
    # Mountains
    draw.polygon(
        [
            (int(s * 0.27), int(s * 0.69)),
            (int(s * 0.48), int(s * 0.49)),
            (int(s * 0.61), int(s * 0.62)),
            (int(s * 0.73), int(s * 0.69)),
        ],
        fill="#FFFFFF",
    )
    draw.polygon(
        [
            (int(s * 0.50), int(s * 0.69)),
            (int(s * 0.63), int(s * 0.52)),
            (int(s * 0.74), int(s * 0.69)),
        ],
        fill="#DBEAFE",
    )

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img)


def _create_upload_icon(size: int = 44, bg_color: str = "#EFF6FF") -> ImageTk.PhotoImage:
    """Render a smooth anti-aliased upload-cloud icon for the drop zone."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Soft circular halo
    draw.ellipse((0, 0, s - 1, s - 1), fill="#DBEAFE" if bg_color == COLORS["primary_soft"] else "#BFDBFE")

    stroke = COLORS["primary"]
    lw = int(s * 0.065)
    cx = s // 2

    # Upward arrow shaft
    draw.line(
        [(cx, int(s * 0.30)), (cx, int(s * 0.61))],
        fill=stroke,
        width=lw,
    )
    # Arrow head
    draw.line(
        [(int(s * 0.36), int(s * 0.44)), (cx, int(s * 0.30)), (int(s * 0.64), int(s * 0.44))],
        fill=stroke,
        width=lw,
        joint="curve",
    )
    # Tray
    draw.line(
        [
            (int(s * 0.28), int(s * 0.60)),
            (int(s * 0.28), int(s * 0.72)),
            (int(s * 0.72), int(s * 0.72)),
            (int(s * 0.72), int(s * 0.60)),
        ],
        fill=stroke,
        width=lw,
        joint="curve",
    )

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img)


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs: Any,
) -> int:
    """Draw a smooth rounded rectangle on a Tk Canvas."""
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class HeicConverterApp:
    """Main Tkinter desktop application for converting HEIC/HEIF images."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.configure(bg=COLORS["bg_page"])
        self.root.minsize(740, 600)

        # Keep references to PhotoImage objects so Python GC doesn't clear them
        self._app_icon: ImageTk.PhotoImage | None = None
        self._header_icon: ImageTk.PhotoImage | None = None
        self._upload_icon_idle: ImageTk.PhotoImage | None = None
        self._upload_icon_active: ImageTk.PhotoImage | None = None

        # Application state
        self.selected_files: list[Path] = []
        self.file_item_ids: dict[str, str] = {}  # resolved casefolded path -> treeview iid
        self.output_dir: Path | None = None
        self.last_output_dir: Path | None = None
        self.is_converting = False
        self.cancel_event = threading.Event()
        self.event_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._drop_active = False
        self._current_results: list[ConversionResult] = []
        self._quality_var = tk.IntVar(value=DEFAULT_QUALITY)
        self._format_var = tk.StringVar(value="JPG")
        self._output_dir_var = tk.StringVar(value="Same folder as original image")
        self._open_after_var = tk.BooleanVar(value=True)
        self._overwrite_var = tk.BooleanVar(value=False)
        self._status_var = tk.StringVar(
            value="Ready — drag & drop or browse HEIC/HEIF images to begin."
        )
        self._percent_var = tk.StringVar(value="")
        self._count_var = tk.StringVar(value="0 files")

        self._setup_icons()
        self._setup_styles()
        self._build_ui()
        self._configure_drag_and_drop()
        self._center_window(900, 740)
        self._update_quality_controls()
        self._update_action_states()

        # Check HEIF dependency early and inform user politely if missing
        try:
            ensure_heif_support()
        except RuntimeError as exc:
            messagebox.showwarning(
                "Missing Dependency",
                f"{exc}\n\n(Original import error: {HEIF_IMPORT_ERROR})",
                parent=self.root,
            )

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_events()

    # ------------------------------------------------------------------
    # Setup & Styling
    # ------------------------------------------------------------------
    def _setup_icons(self) -> None:
        try:
            self._app_icon = _create_app_icon(64)
            self._header_icon = _create_app_icon(38)
            self.root.iconphoto(True, self._app_icon)
            self._upload_icon_idle = _create_upload_icon(46, COLORS["primary_soft"])
            self._upload_icon_active = _create_upload_icon(46, COLORS["drop_active_bg"])
        except Exception:
            pass

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        # 'clam' allows reliable custom button, treeview, and progressbar colors
        style.theme_use("clam")

        style.configure(
            ".",
            font=(FONT_FAMILY, 9),
            background=COLORS["bg_card"],
            foreground=COLORS["text_primary"],
        )

        # Primary Blue Button
        style.configure(
            "Primary.TButton",
            background=COLORS["primary"],
            foreground="#FFFFFF",
            borderwidth=0,
            focusthickness=0,
            padding=(18, 9),
            font=(FONT_FAMILY, 10, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", COLORS["primary_disabled"]),
                ("pressed", COLORS["primary_pressed"]),
                ("active", COLORS["primary_hover"]),
            ],
            foreground=[("disabled", "#F8FAFC")],
        )

        # Secondary Outlined Button
        style.configure(
            "Secondary.TButton",
            background="#FFFFFF",
            foreground=COLORS["text_primary"],
            bordercolor=COLORS["border_strong"],
            lightcolor=COLORS["border_strong"],
            darkcolor=COLORS["border_strong"],
            borderwidth=1,
            relief="solid",
            focusthickness=0,
            padding=(12, 7),
            font=(FONT_FAMILY, 9),
        )
        style.map(
            "Secondary.TButton",
            background=[
                ("disabled", "#F8FAFC"),
                ("pressed", "#E2E8F0"),
                ("active", COLORS["hover_secondary"]),
            ],
            foreground=[("disabled", "#94A3B8")],
        )

        # Soft Blue Accent Button (used in drop zone)
        style.configure(
            "AccentSoft.TButton",
            background=COLORS["primary"],
            foreground="#FFFFFF",
            borderwidth=0,
            focusthickness=0,
            padding=(16, 7),
            font=(FONT_FAMILY, 9, "bold"),
        )
        style.map(
            "AccentSoft.TButton",
            background=[
                ("disabled", COLORS["primary_disabled"]),
                ("pressed", COLORS["primary_pressed"]),
                ("active", COLORS["primary_hover"]),
            ],
        )

        # Subtle Danger Button (Clear All)
        style.configure(
            "GhostDanger.TButton",
            background=COLORS["bg_card"],
            foreground=COLORS["danger_text"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            borderwidth=1,
            relief="solid",
            focusthickness=0,
            padding=(10, 4),
            font=(FONT_FAMILY, 9),
        )
        style.map(
            "GhostDanger.TButton",
            background=[
                ("disabled", COLORS["bg_card"]),
                ("active", COLORS["danger_hover"]),
            ],
            foreground=[("disabled", "#CBD5E1")],
        )

        # Small Secondary Button (toolbar)
        style.configure(
            "SmallSecondary.TButton",
            background=COLORS["bg_card"],
            foreground=COLORS["text_secondary"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            borderwidth=1,
            relief="solid",
            focusthickness=0,
            padding=(10, 4),
            font=(FONT_FAMILY, 9),
        )
        style.map(
            "SmallSecondary.TButton",
            background=[
                ("disabled", COLORS["bg_card"]),
                ("active", COLORS["hover_secondary"]),
            ],
            foreground=[("disabled", "#CBD5E1")],
        )

        # Combobox
        style.configure(
            "Modern.TCombobox",
            fieldbackground="#FFFFFF",
            background="#FFFFFF",
            foreground=COLORS["text_primary"],
            bordercolor=COLORS["border_strong"],
            lightcolor=COLORS["border_strong"],
            darkcolor=COLORS["border_strong"],
            arrowcolor=COLORS["primary"],
            padding=(8, 5),
            font=(FONT_FAMILY, 9, "bold"),
        )
        style.map(
            "Modern.TCombobox",
            fieldbackground=[("readonly", "#FFFFFF"), ("disabled", "#F1F5F9")],
            foreground=[("readonly", COLORS["text_primary"]), ("disabled", "#94A3B8")],
        )

        # Checkbutton
        style.configure(
            "Modern.TCheckbutton",
            background=COLORS["bg_card"],
            foreground=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
            focuscolor=COLORS["bg_card"],
        )
        style.map(
            "Modern.TCheckbutton",
            background=[("active", COLORS["bg_card"])],
            foreground=[("disabled", "#94A3B8")],
        )

        # Horizontal Scale
        style.configure(
            "Modern.Horizontal.TScale",
            background=COLORS["bg_card"],
            troughcolor=COLORS["track"],
            bordercolor=COLORS["bg_card"],
        )

        # Progressbar
        style.configure(
            "Modern.Horizontal.TProgressbar",
            troughcolor=COLORS["track"],
            background=COLORS["primary"],
            bordercolor=COLORS["track"],
            lightcolor=COLORS["primary"],
            darkcolor=COLORS["primary"],
            thickness=10,
        )

        # Treeview
        style.configure(
            "Files.Treeview",
            background="#FFFFFF",
            fieldbackground="#FFFFFF",
            foreground=COLORS["text_primary"],
            rowheight=32,
            borderwidth=0,
            font=(FONT_FAMILY, 9),
        )
        style.configure(
            "Files.Treeview.Heading",
            background="#F1F5F9",
            foreground=COLORS["text_secondary"],
            borderwidth=0,
            relief="flat",
            padding=(10, 7),
            font=(FONT_FAMILY, 9, "bold"),
        )
        style.map(
            "Files.Treeview.Heading",
            background=[("active", "#E2E8F0")],
        )
        style.map(
            "Files.Treeview",
            background=[("selected", COLORS["row_select"])],
            foreground=[("selected", COLORS["text_primary"])],
        )

        # Scrollbar
        style.configure(
            "Modern.Vertical.TScrollbar",
            background="#CBD5E1",
            troughcolor="#F1F5F9",
            bordercolor="#F1F5F9",
            arrowcolor=COLORS["text_muted"],
            relief="flat",
        )
        style.map(
            "Modern.Vertical.TScrollbar",
            background=[("active", "#94A3B8")],
        )

    def _center_window(self, width: int, height: int) -> None:
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2 - 20)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        container = tk.Frame(self.root, bg=COLORS["bg_page"], padx=22, pady=16)
        container.pack(fill="both", expand=True)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(2, weight=1)  # File table expands responsively

        self._build_header(container)
        self._build_drop_zone_card(container)
        self._build_file_list_card(container)
        self._build_settings_card(container)
        self._build_footer(container)

    def _make_card(self, parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            bd=0,
        )

    def _build_header(self, parent: tk.Widget) -> None:
        header = tk.Frame(parent, bg=COLORS["bg_page"])
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(1, weight=1)

        if self._header_icon is not None:
            icon_lbl = tk.Label(header, image=self._header_icon, bg=COLORS["bg_page"])
            icon_lbl.grid(row=0, column=0, rowspan=2, padx=(0, 12), sticky="w")

        title_lbl = tk.Label(
            header,
            text=APP_TITLE,
            bg=COLORS["bg_page"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 16, "bold"),
        )
        title_lbl.grid(row=0, column=1, sticky="sw")

        subtitle_lbl = tk.Label(
            header,
            text="Convert HEIC / HEIF photos to JPG, PNG, or WEBP with maximum quality",
            bg=COLORS["bg_page"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
        )
        subtitle_lbl.grid(row=1, column=1, sticky="nw")

        badge = tk.Frame(
            header,
            bg=COLORS["primary_soft"],
            highlightbackground="#BFDBFE",
            highlightthickness=1,
            padx=10,
            pady=4,
        )
        badge.grid(row=0, column=2, rowspan=2, sticky="e")
        tk.Label(
            badge,
            text="●  100% Local & Private",
            bg=COLORS["primary_soft"],
            fg=COLORS["primary"],
            font=(FONT_FAMILY, 8, "bold"),
        ).pack()

    def _build_drop_zone_card(self, parent: tk.Widget) -> None:
        card = self._make_card(parent)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        card.configure(padx=14, pady=12)

        self.drop_canvas = tk.Canvas(
            card,
            height=148,
            bg=COLORS["bg_card"],
            highlightthickness=0,
            cursor="hand2",
        )
        self.drop_canvas.pack(fill="x", expand=True)

        # Embedded controls inside drop zone
        self._drop_inner = tk.Frame(self.drop_canvas, bg=COLORS["primary_soft"])
        self._drop_icon_lbl = tk.Label(
            self._drop_inner,
            bg=COLORS["primary_soft"],
            image=self._upload_icon_idle,
        )
        self._drop_icon_lbl.pack(pady=(0, 4))

        self._drop_title_lbl = tk.Label(
            self._drop_inner,
            text=(
                "Drag & drop HEIC / HEIF images here"
                if HAS_DND
                else "Click below to select HEIC / HEIF images"
            ),
            bg=COLORS["primary_soft"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 11, "bold"),
        )
        self._drop_title_lbl.pack()

        exts = ", ".join(SUPPORTED_INPUT_EXTENSIONS)
        sub_text = (
            f"Supports {exts} files and folders"
            if HAS_DND
            else f"Install 'tkinterdnd2' for drag-and-drop • Supports {exts}"
        )
        self._drop_sub_lbl = tk.Label(
            self._drop_inner,
            text=sub_text,
            bg=COLORS["primary_soft"],
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 8),
        )
        self._drop_sub_lbl.pack(pady=(2, 8))

        btn_row = tk.Frame(self._drop_inner, bg=COLORS["primary_soft"])
        btn_row.pack()

        self.browse_btn = ttk.Button(
            btn_row,
            text="Browse Files",
            style="AccentSoft.TButton",
            command=self._browse_files,
            cursor="hand2",
        )
        self.browse_btn.pack(side="left", padx=(0, 8))

        self.add_folder_btn = ttk.Button(
            btn_row,
            text="Add Folder",
            style="Secondary.TButton",
            command=self._browse_folder,
            cursor="hand2",
        )
        self.add_folder_btn.pack(side="left")

        self._drop_window_id = self.drop_canvas.create_window(
            0, 0, window=self._drop_inner, anchor="center"
        )
        self.drop_canvas.bind("<Configure>", self._render_drop_zone)
        self.drop_canvas.bind("<Button-1>", self._on_drop_zone_click)
        for widget in (self._drop_inner, self._drop_icon_lbl, self._drop_title_lbl, self._drop_sub_lbl):
            widget.bind("<Button-1>", self._on_drop_zone_click)

    def _render_drop_zone(self, _event: Any = None) -> None:
        w = max(self.drop_canvas.winfo_width(), 200)
        h = max(self.drop_canvas.winfo_height(), 120)

        bg = COLORS["drop_active_bg"] if self._drop_active else COLORS["primary_soft"]
        border = (
            COLORS["drop_active_border"]
            if self._drop_active
            else COLORS["primary_soft_border"]
        )

        self.drop_canvas.delete("bg_shape")
        _draw_rounded_rect(
            self.drop_canvas,
            3,
            3,
            w - 3,
            h - 3,
            14,
            fill=bg,
            outline=border,
            width=2,
            dash=(7, 5),
            tags="bg_shape",
        )
        self.drop_canvas.tag_lower("bg_shape")
        self.drop_canvas.coords(self._drop_window_id, w / 2, h / 2)

        # Sync embedded widget backgrounds
        self._drop_inner.configure(bg=bg)
        self._drop_icon_lbl.configure(
            bg=bg,
            image=self._upload_icon_active if self._drop_active else self._upload_icon_idle,
        )
        self._drop_title_lbl.configure(
            bg=bg,
            text=(
                "Release to add images"
                if self._drop_active
                else (
                    "Drag & drop HEIC / HEIF images here"
                    if HAS_DND
                    else "Click below to select HEIC / HEIF images"
                )
            ),
        )
        self._drop_sub_lbl.configure(bg=bg)
        for child in self._drop_inner.winfo_children():
            if isinstance(child, tk.Frame):
                child.configure(bg=bg)

    def _build_file_list_card(self, parent: tk.Widget) -> None:
        card = self._make_card(parent)
        card.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(1, weight=1)

        # Toolbar row
        toolbar = tk.Frame(card, bg=COLORS["bg_card"], padx=14, pady=9)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.grid_columnconfigure(1, weight=1)

        tk.Label(
            toolbar,
            text="Selected Images",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 10, "bold"),
        ).grid(row=0, column=0, sticky="w")

        self.count_label = tk.Label(
            toolbar,
            textvariable=self._count_var,
            bg=COLORS["primary_soft"],
            fg=COLORS["primary"],
            font=(FONT_FAMILY, 8, "bold"),
            padx=8,
            pady=2,
        )
        self.count_label.grid(row=0, column=1, sticky="w", padx=(10, 0))

        self.remove_btn = ttk.Button(
            toolbar,
            text="Remove Selected",
            style="SmallSecondary.TButton",
            command=self._remove_selected,
            cursor="hand2",
        )
        self.remove_btn.grid(row=0, column=2, padx=(0, 6))

        self.clear_btn = ttk.Button(
            toolbar,
            text="Clear All",
            style="GhostDanger.TButton",
            command=self._clear_all,
            cursor="hand2",
        )
        self.clear_btn.grid(row=0, column=3)

        # Subtle divider
        tk.Frame(card, bg=COLORS["border"], height=1).grid(row=0, column=0, sticky="sew")

        # Table area
        table_frame = tk.Frame(card, bg=COLORS["bg_card"])
        table_frame.grid(row=1, column=0, sticky="nsew", padx=1, pady=(0, 1))
        table_frame.grid_columnconfigure(0, weight=1)
        table_frame.grid_rowconfigure(0, weight=1)

        columns = ("filename", "size", "status", "details")
        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
            style="Files.Treeview",
        )
        self.tree.heading("filename", text="File Name", anchor="w")
        self.tree.heading("size", text="Size", anchor="e")
        self.tree.heading("status", text="Status", anchor="center")
        self.tree.heading("details", text="Output / Message", anchor="w")

        self.tree.column("filename", width=250, minwidth=150, anchor="w", stretch=True)
        self.tree.column("size", width=95, minwidth=75, anchor="e", stretch=False)
        self.tree.column("status", width=120, minwidth=95, anchor="center", stretch=False)
        self.tree.column("details", width=310, minwidth=180, anchor="w", stretch=True)

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.tree.yview,
            style="Modern.Vertical.TScrollbar",
        )
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        # Row status color tags
        self.tree.tag_configure("odd", background="#FFFFFF")
        self.tree.tag_configure("even", background=COLORS["row_alt"])
        self.tree.tag_configure("pending", foreground=COLORS["text_primary"])
        self.tree.tag_configure("converting", foreground=COLORS["primary"])
        self.tree.tag_configure("done", foreground=COLORS["success"])
        self.tree.tag_configure("error", foreground=COLORS["error"])

        # Keyboard & double-click bindings
        self.tree.bind("<Delete>", lambda _e: self._remove_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_action_states())
        self.tree.bind("<Double-1>", self._on_row_double_click)

        # Empty-state overlay inside table
        self._empty_label = tk.Label(
            table_frame,
            text="No images added yet.\nDrag & drop HEIC/HEIF files above or click 'Browse Files'.",
            bg="#FFFFFF",
            fg=COLORS["text_muted"],
            font=(FONT_FAMILY, 9),
            justify="center",
        )
        self._empty_label.place(relx=0.5, rely=0.55, anchor="center")

    def _build_settings_card(self, parent: tk.Widget) -> None:
        card = self._make_card(parent)
        card.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        card.configure(padx=16, pady=12)
        card.grid_columnconfigure(1, weight=1)

        # Row 0: Output Format + Quality Slider
        top_row = tk.Frame(card, bg=COLORS["bg_card"])
        top_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        top_row.grid_columnconfigure(3, weight=1)

        tk.Label(
            top_row,
            text="Output Format",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.format_combo = ttk.Combobox(
            top_row,
            textvariable=self._format_var,
            values=list(OUTPUT_FORMATS.keys()),
            state="readonly",
            width=10,
            style="Modern.TCombobox",
        )
        self.format_combo.grid(row=0, column=1, sticky="w", padx=(0, 28))
        self.format_combo.bind("<<ComboboxSelected>>", self._on_format_changed)

        tk.Label(
            top_row,
            text="Image Quality",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
        ).grid(row=0, column=2, sticky="w", padx=(0, 10))

        self.quality_scale = ttk.Scale(
            top_row,
            from_=60,
            to=100,
            orient="horizontal",
            variable=self._quality_var,
            command=self._on_quality_changed,
            style="Modern.Horizontal.TScale",
        )
        self.quality_scale.grid(row=0, column=3, sticky="ew", padx=(0, 10))

        self.quality_badge = tk.Label(
            top_row,
            text=f"{DEFAULT_QUALITY}% (High)",
            bg=COLORS["primary_soft"],
            fg=COLORS["primary"],
            font=(FONT_FAMILY, 8, "bold"),
            width=15,
            pady=3,
        )
        self.quality_badge.grid(row=0, column=4, sticky="e")

        # Row 1: Output Folder selector
        folder_row = tk.Frame(card, bg=COLORS["bg_card"])
        folder_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        folder_row.grid_columnconfigure(1, weight=1)

        tk.Label(
            folder_row,
            text="Output Folder",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=(FONT_FAMILY, 9, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=(0, 12))

        self.folder_entry = tk.Entry(
            folder_row,
            textvariable=self._output_dir_var,
            state="readonly",
            readonlybackground="#F8FAFC",
            fg=COLORS["text_secondary"],
            relief="solid",
            bd=1,
            highlightthickness=0,
            highlightbackground=COLORS["border"],
            font=(FONT_FAMILY, 9),
        )
        self.folder_entry.configure(
            highlightbackground=COLORS["border_strong"],
            highlightthickness=1,
            bd=0,
        )
        self.folder_entry.grid(row=0, column=1, sticky="ew", ipady=5, padx=(0, 8))

        self.choose_folder_btn = ttk.Button(
            folder_row,
            text="Choose Folder",
            style="Secondary.TButton",
            command=self._choose_output_folder,
            cursor="hand2",
        )
        self.choose_folder_btn.grid(row=0, column=2, padx=(0, 6))

        self.reset_folder_btn = ttk.Button(
            folder_row,
            text="Use Source",
            style="Secondary.TButton",
            command=self._reset_output_folder,
            cursor="hand2",
        )
        self.reset_folder_btn.grid(row=0, column=3)

        # Row 2: Checkboxes
        opts_row = tk.Frame(card, bg=COLORS["bg_card"])
        opts_row.grid(row=2, column=0, columnspan=2, sticky="ew")

        self.open_after_cb = ttk.Checkbutton(
            opts_row,
            text="Open output folder after conversion",
            variable=self._open_after_var,
            style="Modern.TCheckbutton",
            cursor="hand2",
        )
        self.open_after_cb.pack(side="left", padx=(0, 22))

        self.overwrite_cb = ttk.Checkbutton(
            opts_row,
            text="Overwrite existing files (otherwise auto-rename)",
            variable=self._overwrite_var,
            style="Modern.TCheckbutton",
            cursor="hand2",
        )
        self.overwrite_cb.pack(side="left")

    def _build_footer(self, parent: tk.Widget) -> None:
        footer = tk.Frame(parent, bg=COLORS["bg_page"])
        footer.grid(row=4, column=0, sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        # Status & Action Buttons Row
        top = tk.Frame(footer, bg=COLORS["bg_page"])
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.grid_columnconfigure(0, weight=1)

        status_box = tk.Frame(top, bg=COLORS["bg_page"])
        status_box.grid(row=0, column=0, sticky="ew", padx=(0, 14))
        status_box.grid_columnconfigure(0, weight=1)

        self.status_label = tk.Label(
            status_box,
            textvariable=self._status_var,
            bg=COLORS["bg_page"],
            fg=COLORS["text_secondary"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="ew")

        self.percent_label = tk.Label(
            status_box,
            textvariable=self._percent_var,
            bg=COLORS["bg_page"],
            fg=COLORS["primary"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="e",
        )
        self.percent_label.grid(row=0, column=1, sticky="e", padx=(8, 0))

        btn_box = tk.Frame(top, bg=COLORS["bg_page"])
        btn_box.grid(row=0, column=1, sticky="e")

        self.open_folder_btn = ttk.Button(
            btn_box,
            text="Open Folder",
            style="Secondary.TButton",
            command=self._open_current_output_folder,
            cursor="hand2",
        )
        self.open_folder_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = ttk.Button(
            btn_box,
            text="Cancel",
            style="Secondary.TButton",
            command=self._cancel_conversion,
            cursor="hand2",
        )

        self.convert_btn = ttk.Button(
            btn_box,
            text="Convert Images",
            style="Primary.TButton",
            command=self._start_conversion,
            cursor="hand2",
        )
        self.convert_btn.pack(side="left")

        # Progress bar
        self.progress = ttk.Progressbar(
            footer,
            orient="horizontal",
            mode="determinate",
            maximum=100,
            value=0,
            style="Modern.Horizontal.TProgressbar",
        )
        self.progress.grid(row=1, column=0, sticky="ew")

    # ------------------------------------------------------------------
    # Drag-and-Drop Setup
    # ------------------------------------------------------------------
    def _configure_drag_and_drop(self) -> None:
        if not HAS_DND or DND_FILES is None:
            return
        targets = (self.drop_canvas, self._drop_inner, self.tree)
        for widget in targets:
            try:
                widget.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._on_drop_files)  # type: ignore[attr-defined]
                widget.dnd_bind("<<DragEnter>>", self._on_drag_enter)  # type: ignore[attr-defined]
                widget.dnd_bind("<<DragLeave>>", self._on_drag_leave)  # type: ignore[attr-defined]
            except Exception:
                pass

    def _on_drag_enter(self, event: Any) -> str:
        if not self.is_converting:
            self._drop_active = True
            self._render_drop_zone()
        return getattr(event, "action", "copy")

    def _on_drag_leave(self, _event: Any) -> None:
        if self._drop_active:
            self._drop_active = False
            self._render_drop_zone()

    def _on_drop_files(self, event: Any) -> None:
        self._drop_active = False
        self._render_drop_zone()
        if self.is_converting:
            return

        raw_data = getattr(event, "data", "")
        if not raw_data:
            return

        try:
            paths = list(self.root.tk.splitlist(raw_data))
        except tk.TclError:
            paths = raw_data.split()

        self._add_paths(paths)

    # ------------------------------------------------------------------
    # File Management Actions
    # ------------------------------------------------------------------
    def _on_drop_zone_click(self, _event: Any) -> None:
        if not self.is_converting:
            self._browse_files()

    def _browse_files(self) -> None:
        if self.is_converting:
            return
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_INPUT_EXTENSIONS)
        files = filedialog.askopenfilenames(
            parent=self.root,
            title="Select HEIC / HEIF Images",
            filetypes=[
                ("HEIC/HEIF Images", patterns),
                ("All Files", "*.*"),
            ],
        )
        if files:
            self._add_paths(files)

    def _browse_folder(self) -> None:
        if self.is_converting:
            return
        folder = filedialog.askdirectory(
            parent=self.root,
            title="Select Folder Containing HEIC / HEIF Images",
        )
        if folder:
            self._add_paths([folder])

    def _add_paths(self, raw_paths: list[str] | tuple[str, ...]) -> None:
        supported, unsupported = collect_heic_files(raw_paths, recursive=True)

        added_count = 0
        duplicate_count = 0

        for path in supported:
            key = self._path_key(path)
            if key in self.file_item_ids:
                duplicate_count += 1
                continue

            try:
                size_str = format_file_size(path.stat().st_size)
            except OSError:
                size_str = "—"

            row_stripe = "even" if len(self.selected_files) % 2 else "odd"
            iid = self.tree.insert(
                "",
                "end",
                values=(path.name, size_str, "Pending", str(path.parent)),
                tags=(row_stripe, "pending"),
            )
            self.selected_files.append(path)
            self.file_item_ids[key] = iid
            added_count += 1

        self._refresh_queue_ui()

        parts: list[str] = []
        if added_count:
            parts.append(f"Added {added_count} image{'s' if added_count != 1 else ''}")
        if duplicate_count:
            parts.append(f"{duplicate_count} duplicate{'s' if duplicate_count != 1 else ''} skipped")
        if unsupported:
            parts.append(
                f"{len(unsupported)} unsupported file{'s' if len(unsupported) != 1 else ''} skipped"
            )

        if parts:
            self._status_var.set(" · ".join(parts) + ".")
            self.progress["value"] = 0
            self._percent_var.set("")

        if unsupported and added_count == 0:
            sample = "\n".join(f"• {p.name}" for p in unsupported[:5])
            extra = f"\n…and {len(unsupported) - 5} more." if len(unsupported) > 5 else ""
            messagebox.showwarning(
                "Unsupported Files",
                "Only HEIC/HEIF images are supported "
                f"({', '.join(SUPPORTED_INPUT_EXTENSIONS)}).\n\n"
                f"Skipped:\n{sample}{extra}",
                parent=self.root,
            )

    def _remove_selected(self) -> None:
        if self.is_converting:
            return
        selected_iids = set(self.tree.selection())
        if not selected_iids:
            return

        new_files: list[Path] = []
        for path in self.selected_files:
            key = self._path_key(path)
            iid = self.file_item_ids.get(key)
            if iid in selected_iids:
                self.tree.delete(iid)
                del self.file_item_ids[key]
            else:
                new_files.append(path)

        self.selected_files = new_files
        self._restripe_rows()
        self._refresh_queue_ui()
        self._status_var.set("Removed selected images.")

    def _clear_all(self) -> None:
        if self.is_converting or not self.selected_files:
            return
        self.tree.delete(*self.tree.get_children())
        self.selected_files.clear()
        self.file_item_ids.clear()
        self._current_results.clear()
        self.progress["value"] = 0
        self._percent_var.set("")
        self._refresh_queue_ui()
        self._status_var.set("Queue cleared — ready for new images.")

    def _restripe_rows(self) -> None:
        for idx, path in enumerate(self.selected_files):
            iid = self.file_item_ids.get(self._path_key(path))
            if not iid:
                continue
            current_tags = set(self.tree.item(iid, "tags"))
            current_tags.discard("odd")
            current_tags.discard("even")
            current_tags.add("even" if idx % 2 else "odd")
            self.tree.item(iid, tags=tuple(current_tags))

    def _refresh_queue_ui(self) -> None:
        count = len(self.selected_files)
        total_bytes = 0
        for p in self.selected_files:
            try:
                total_bytes += p.stat().st_size
            except OSError:
                pass

        if count == 0:
            self._count_var.set("0 files")
            self._empty_label.place(relx=0.5, rely=0.55, anchor="center")
        else:
            label = "1 file" if count == 1 else f"{count} files"
            self._count_var.set(f"{label}  ·  {format_file_size(total_bytes)}")
            self._empty_label.place_forget()

        self._update_action_states()

    def _on_row_double_click(self, _event: Any) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        # Open destination folder for completed file, or source folder otherwise
        for result in self._current_results:
            if self.file_item_ids.get(self._path_key(result.source_path)) == iid:
                if result.success and result.output_path is not None:
                    open_folder_in_explorer(result.output_path.parent)
                    return
                open_folder_in_explorer(result.source_path.parent)
                return

        for path in self.selected_files:
            if self.file_item_ids.get(self._path_key(path)) == iid:
                open_folder_in_explorer(path.parent)
                return

    # ------------------------------------------------------------------
    # Settings Actions
    # ------------------------------------------------------------------
    def _on_format_changed(self, _event: Any = None) -> None:
        self._update_quality_controls()

    def _on_quality_changed(self, value: str) -> None:
        q = int(round(float(value)))
        self._quality_var.set(q)
        self._update_quality_badge()

    def _update_quality_controls(self) -> None:
        fmt = self._format_var.get().upper()
        if fmt == "PNG":
            self.quality_scale.state(["disabled"])
        else:
            if not self.is_converting:
                self.quality_scale.state(["!disabled"])
        self._update_quality_badge()

    def _update_quality_badge(self) -> None:
        fmt = self._format_var.get().upper()
        q = int(self._quality_var.get())
        if fmt == "PNG":
            self.quality_badge.configure(text="Lossless PNG")
        elif fmt == "WEBP" and q == 100:
            self.quality_badge.configure(text="100% Lossless")
        elif q >= 92:
            self.quality_badge.configure(text=f"{q}% (Best)")
        elif q >= 80:
            self.quality_badge.configure(text=f"{q}% (High)")
        else:
            self.quality_badge.configure(text=f"{q}% (Smaller)")

    def _choose_output_folder(self) -> None:
        if self.is_converting:
            return
        initial = str(self.output_dir) if self.output_dir else (
            str(self.selected_files[0].parent) if self.selected_files else ""
        )
        folder = filedialog.askdirectory(
            parent=self.root,
            title="Select Output Folder",
            initialdir=initial or None,
        )
        if folder:
            self.output_dir = Path(folder)
            self._output_dir_var.set(str(self.output_dir))
            self._update_action_states()

    def _reset_output_folder(self) -> None:
        if self.is_converting:
            return
        self.output_dir = None
        self._output_dir_var.set("Same folder as original image")
        self._update_action_states()

    def _open_current_output_folder(self) -> None:
        target = self.last_output_dir or self.output_dir
        if target is None and self.selected_files:
            target = self.selected_files[0].parent
        if target is None:
            return
        if not open_folder_in_explorer(target):
            messagebox.showerror(
                "Could Not Open Folder",
                f"Unable to open folder:\n{target}",
                parent=self.root,
            )

    # ------------------------------------------------------------------
    # Conversion Pipeline (Background Thread + Queue)
    # ------------------------------------------------------------------
    def _start_conversion(self) -> None:
        if self.is_converting:
            return
        if not self.selected_files:
            messagebox.showinfo(
                "No Images Selected",
                "Please add at least one HEIC/HEIF image before converting.",
                parent=self.root,
            )
            return

        # Verify output folder is writable/creatable
        if self.output_dir is not None:
            try:
                self.output_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror(
                    "Invalid Output Folder",
                    f"Cannot access or create output folder:\n{self.output_dir}\n\n{exc}",
                    parent=self.root,
                )
                return

        self.is_converting = True
        self.cancel_event.clear()
        self._current_results = []
        self.progress["value"] = 0
        self._percent_var.set("0%")

        # Reset row statuses to Pending for fresh run
        for idx, path in enumerate(self.selected_files):
            iid = self.file_item_ids.get(self._path_key(path))
            if iid:
                stripe = "even" if idx % 2 else "odd"
                try:
                    size_str = format_file_size(path.stat().st_size)
                except OSError:
                    size_str = "—"
                self.tree.item(
                    iid,
                    values=(path.name, size_str, "Queued", "Waiting…"),
                    tags=(stripe, "pending"),
                )

        files_snapshot = list(self.selected_files)
        fmt = self._format_var.get().upper()
        out_dir = self.output_dir
        quality = int(self._quality_var.get())
        overwrite = bool(self._overwrite_var.get())

        self._update_action_states()
        self._status_var.set(f"Starting batch conversion of {len(files_snapshot)} image(s)…")

        worker = threading.Thread(
            target=self._conversion_worker,
            args=(files_snapshot, fmt, out_dir, quality, overwrite),
            daemon=True,
        )
        worker.start()

    def _conversion_worker(
        self,
        files: list[Path],
        output_format: str,
        output_dir: Path | None,
        quality: int,
        overwrite: bool,
    ) -> None:
        def on_start(index: int, total: int, path: Path) -> None:
            self.event_queue.put(("start", (index, total, path)))

        def on_complete(index: int, total: int, result: ConversionResult) -> None:
            self.event_queue.put(("complete", (index, total, result)))

        results = convert_batch(
            paths=files,
            output_format=output_format,
            output_dir=output_dir,
            quality=quality,
            overwrite=overwrite,
            on_start=on_start,
            on_complete=on_complete,
            cancel_event=self.cancel_event,
        )
        self.event_queue.put(("done", (results, self.cancel_event.is_set(), output_dir)))

    def _cancel_conversion(self) -> None:
        if not self.is_converting:
            return
        self.cancel_event.set()
        self.cancel_btn.state(["disabled"])
        self._status_var.set("Cancelling after the current image finishes…")

    def _poll_events(self) -> None:
        try:
            while True:
                event_type, payload = self.event_queue.get_nowait()
                if event_type == "start":
                    self._handle_file_start(*payload)
                elif event_type == "complete":
                    self._handle_file_complete(*payload)
                elif event_type == "done":
                    self._handle_batch_done(*payload)
        except queue.Empty:
            pass
        self.root.after(40, self._poll_events)

    def _handle_file_start(self, index: int, total: int, path: Path) -> None:
        iid = self.file_item_ids.get(self._path_key(path))
        if iid:
            values = list(self.tree.item(iid, "values"))
            values[2] = "Converting…"
            values[3] = "Processing locally…"
            stripe = "even" if index % 2 else "odd"
            self.tree.item(iid, values=values, tags=(stripe, "converting"))
            self.tree.see(iid)
        self._status_var.set(f"Converting {index + 1} of {total}: {path.name}")

    def _handle_file_complete(
        self, index: int, total: int, result: ConversionResult
    ) -> None:
        self._current_results.append(result)
        iid = self.file_item_ids.get(self._path_key(result.source_path))
        stripe = "even" if index % 2 else "odd"

        if iid:
            in_size = format_file_size(result.input_size)
            if result.success and result.output_path is not None:
                out_size = format_file_size(result.output_size)
                dims = f"{result.width}×{result.height}" if result.width and result.height else ""
                detail = f"→ {result.output_path.name} ({out_size})"
                if dims:
                    detail += f" · {dims}"
                self.tree.item(
                    iid,
                    values=(result.source_path.name, in_size, "✓ Done", detail),
                    tags=(stripe, "done"),
                )
            else:
                self.tree.item(
                    iid,
                    values=(
                        result.source_path.name,
                        in_size,
                        "✗ Error",
                        result.error_message or "Conversion failed.",
                    ),
                    tags=(stripe, "error"),
                )

        pct = int(round(((index + 1) / max(total, 1)) * 100))
        self.progress["value"] = pct
        self._percent_var.set(f"{pct}%")

    def _handle_batch_done(
        self,
        results: list[ConversionResult],
        cancelled: bool,
        configured_output_dir: Path | None,
    ) -> None:
        self.is_converting = False
        succeeded = [r for r in results if r.success]
        failed = [r for r in results if not r.success]

        if configured_output_dir is not None:
            self.last_output_dir = configured_output_dir
        elif succeeded and succeeded[0].output_path is not None:
            self.last_output_dir = succeeded[0].output_path.parent

        self._update_action_states()

        if cancelled:
            self._status_var.set(
                f"Cancelled — {len(succeeded)} converted, {len(failed)} failed."
            )
        elif failed:
            self._status_var.set(
                f"Completed with errors — {len(succeeded)} converted, {len(failed)} failed."
            )
        else:
            self._status_var.set(
                f"Success — {len(succeeded)} image{'s' if len(succeeded) != 1 else ''} converted successfully!"
            )

        # Open output folder if requested and at least one file succeeded
        if self._open_after_var.get() and succeeded and self.last_output_dir is not None:
            open_folder_in_explorer(self.last_output_dir)

        # Show concise summary dialog
        if failed:
            error_lines = [
                f"• {r.source_path.name}: {r.error_message}" for r in failed[:8]
            ]
            if len(failed) > 8:
                error_lines.append(f"…and {len(failed) - 8} more errors.")
            details = "\n".join(error_lines)
            messagebox.showwarning(
                "Conversion Completed with Errors",
                f"Converted: {len(succeeded)}\nFailed: {len(failed)}\n\n"
                f"Error details:\n{details}",
                parent=self.root,
            )
        elif not cancelled and succeeded:
            out_label = str(self.last_output_dir) if self.last_output_dir else ""
            messagebox.showinfo(
                "Conversion Complete",
                f"Successfully converted {len(succeeded)} "
                f"image{'s' if len(succeeded) != 1 else ''} to {self._format_var.get()}.\n\n"
                f"Saved to:\n{out_label}",
                parent=self.root,
            )

    # ------------------------------------------------------------------
    # State Helpers
    # ------------------------------------------------------------------
    def _update_action_states(self) -> None:
        has_files = bool(self.selected_files)
        has_selection = bool(self.tree.selection())
        has_folder = (
            self.last_output_dir is not None
            or self.output_dir is not None
            or has_files
        )

        if self.is_converting:
            self.convert_btn.state(["disabled"])
            self.browse_btn.state(["disabled"])
            self.add_folder_btn.state(["disabled"])
            self.remove_btn.state(["disabled"])
            self.clear_btn.state(["disabled"])
            self.format_combo.state(["disabled"])
            self.quality_scale.state(["disabled"])
            self.choose_folder_btn.state(["disabled"])
            self.reset_folder_btn.state(["disabled"])
            self.open_after_cb.state(["disabled"])
            self.overwrite_cb.state(["disabled"])
            self.open_folder_btn.state(["disabled"])
            self.cancel_btn.state(["!disabled"])
            self.cancel_btn.pack(side="left", padx=(0, 8), before=self.convert_btn)
        else:
            self.cancel_btn.pack_forget()
            self.browse_btn.state(["!disabled"])
            self.add_folder_btn.state(["!disabled"])
            self.format_combo.state(["readonly"])
            self.choose_folder_btn.state(["!disabled"])
            self.reset_folder_btn.state(["!disabled"] if self.output_dir else ["disabled"])
            self.open_after_cb.state(["!disabled"])
            self.overwrite_cb.state(["!disabled"])
            self.convert_btn.state(["!disabled"] if has_files else ["disabled"])
            self.remove_btn.state(["!disabled"] if has_selection else ["disabled"])
            self.clear_btn.state(["!disabled"] if has_files else ["disabled"])
            self.open_folder_btn.state(["!disabled"] if has_folder else ["disabled"])
            self._update_quality_controls()

    @staticmethod
    def _path_key(path: Path) -> str:
        try:
            return str(path.resolve()).casefold()
        except OSError:
            return str(path).casefold()

    def _on_close(self) -> None:
        if self.is_converting:
            should_quit = messagebox.askyesno(
                "Conversion in Progress",
                "Images are still being converted. Stop and close the app?",
                parent=self.root,
            )
            if not should_quit:
                return
            self.cancel_event.set()
        self.root.destroy()


def main() -> None:
    enable_windows_dpi_awareness()
    if HAS_DND and TkinterDnD is not None:
        root = TkinterDnD.Tk()
    else:
        root = tk.Tk()
    HeicConverterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
