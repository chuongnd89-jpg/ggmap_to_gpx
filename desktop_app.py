"""Tkinter Desktop App for Google My Maps -> GPX Exporter."""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from mymaps_gpx import (
    MapLayer,
    ParsedMap,
    build_gpx,
    compute_layer_preview,
    fetch_map_layers,
    sanitize_filename,
)


class MyMapsDesktopApp:
    """Desktop GUI for inspecting Google My Maps layers and exporting GPX 1.1 files."""

    BG = "#0f172a"
    CARD = "#1e293b"
    BORDER = "#334155"
    TEXT = "#f1f5f9"
    MUTED = "#94a3b8"
    ACCENT = "#38bdf8"
    SUCCESS = "#22c55e"
    WARN = "#facc15"

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Google My Maps -> GPX Exporter (Desktop)")
        self.root.geometry("920x640")
        self.root.minsize(780, 540)
        self.root.configure(bg=self.BG)

        self.parsed_map: Optional[ParsedMap] = None
        self.layer_vars: list[tk.BooleanVar] = []
        self.preview_layer_idx: Optional[int] = None

        self.url_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Dán link Google My Maps rồi bấm 'Tải danh sách Route'.")
        self.map_title_var = tk.StringVar(value="Chưa tải bản đồ")
        self.include_wpts_var = tk.BooleanVar(value=True)
        self.skip_auto_var = tk.BooleanVar(value=True)
        self.export_mode_var = tk.StringVar(value="combined")
        self.detail_var = tk.StringVar(value="Chọn một route để xem bản đồ thu nhỏ và thông tin CP.")

        self._setup_styles()
        self._build_ui()

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=self.BG)
        style.configure("Card.TFrame", background=self.CARD)
        style.configure("TLabel", background=self.BG, foreground=self.TEXT, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=self.CARD, foreground=self.TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=self.BG, foreground=self.MUTED, font=("Segoe UI", 9))
        style.configure("CardMuted.TLabel", background=self.CARD, foreground=self.MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=self.BG, foreground=self.TEXT, font=("Segoe UI", 15, "bold"))
        style.configure(
            "Primary.TButton",
            background=self.ACCENT,
            foreground="#082f49",
            font=("Segoe UI", 10, "bold"),
            padding=(12, 7),
        )
        style.configure(
            "Success.TButton",
            background=self.SUCCESS,
            foreground="#052e16",
            font=("Segoe UI", 10, "bold"),
            padding=(14, 8),
        )
        style.configure("Ghost.TButton", background=self.CARD, foreground=self.TEXT, padding=(10, 5))
        style.configure("Card.TCheckbutton", background=self.CARD, foreground=self.TEXT, font=("Segoe UI", 10))
        style.configure("Bg.TCheckbutton", background=self.BG, foreground=self.TEXT, font=("Segoe UI", 9))
        style.configure("Bg.TRadiobutton", background=self.BG, foreground=self.TEXT, font=("Segoe UI", 9))

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header
        ttk.Label(outer, text="Google My Maps → GPX Exporter", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Dán link Google My Maps có nhiều cự ly/layer, tick chọn route và xuất file GPX 1.1 trực tiếp.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 12))

        # URL Input bar
        url_frame = ttk.Frame(outer, style="Card.TFrame", padding=12)
        url_frame.pack(fill=tk.X, pady=(0, 12))

        self.url_entry = tk.Entry(
            url_frame,
            textvariable=self.url_var,
            bg="#0f172a",
            fg=self.TEXT,
            insertbackground=self.TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
            highlightthickness=1,
            highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT,
        )
        self.url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7, padx=(0, 10))
        self.url_entry.bind("<Return>", lambda _e: self.start_fetch())

        self.load_btn = ttk.Button(url_frame, text="Tải danh sách Route", style="Primary.TButton", command=self.start_fetch)
        self.load_btn.pack(side=tk.RIGHT)

        # Main split area (left: route checklist, right: preview canvas & waypoints)
        body = ttk.Frame(outer)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        # Left Panel: Map title + actions + scrollable checkboxes
        left = ttk.Frame(body, style="Card.TFrame", padding=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        top_bar = ttk.Frame(left, style="Card.TFrame")
        top_bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top_bar, textvariable=self.map_title_var, style="Card.TLabel", font=("Segoe UI", 11, "bold")).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(top_bar, text="Chọn hết", style="Ghost.TButton", command=lambda: self.set_all(True)).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        ttk.Button(top_bar, text="Bỏ chọn", style="Ghost.TButton", command=lambda: self.set_all(False)).pack(
            side=tk.RIGHT
        )

        list_container = ttk.Frame(left, style="Card.TFrame")
        list_container.pack(fill=tk.BOTH, expand=True)

        self.list_canvas = tk.Canvas(list_container, bg="#0f172a", highlightthickness=1, highlightbackground=self.BORDER)
        scrollbar = ttk.Scrollbar(list_container, orient=tk.VERTICAL, command=self.list_canvas.yview)
        self.routes_inner = tk.Frame(self.list_canvas, bg="#0f172a")
        self.routes_inner.bind(
            "<Configure>",
            lambda _e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")),
        )
        self.canvas_window = self.list_canvas.create_window((0, 0), window=self.routes_inner, anchor="nw")
        self.list_canvas.bind(
            "<Configure>",
            lambda e: self.list_canvas.itemconfigure(self.canvas_window, width=e.width),
        )
        self.list_canvas.configure(yscrollcommand=scrollbar.set)
        self.list_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Right Panel: Route Preview Canvas + CP details
        right = ttk.Frame(body, style="Card.TFrame", padding=12)
        right.grid(row=0, column=1, sticky="nsew")
        ttk.Label(right, text="Xem trước đường chạy", style="Card.TLabel", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        self.preview_canvas = tk.Canvas(
            right,
            width=280,
            height=280,
            bg="#020617",
            highlightthickness=1,
            highlightbackground=self.BORDER,
        )
        self.preview_canvas.pack(fill=tk.BOTH, expand=False)
        self.preview_canvas.bind("<Configure>", lambda _e: self._redraw_preview())

        ttk.Label(right, textvariable=self.detail_var, style="CardMuted.TLabel", wraplength=300, justify=tk.LEFT).pack(
            anchor="w", fill=tk.X, pady=(10, 0)
        )

        # Options & Export Footer
        footer = ttk.Frame(outer, padding=(0, 12, 0, 0))
        footer.pack(fill=tk.X)

        opts_row = ttk.Frame(footer)
        opts_row.pack(fill=tk.X, pady=(0, 10))
        ttk.Checkbutton(
            opts_row,
            text="Bao gồm Waypoints (CP/mốc)",
            variable=self.include_wpts_var,
            style="Bg.TCheckbutton",
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Checkbutton(
            opts_row,
            text="Bỏ mốc Start/End tự sinh",
            variable=self.skip_auto_var,
            style="Bg.TCheckbutton",
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Radiobutton(
            opts_row,
            text="Gộp 1 file GPX",
            variable=self.export_mode_var,
            value="combined",
            style="Bg.TRadiobutton",
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(
            opts_row,
            text="Xuất riêng từng file",
            variable=self.export_mode_var,
            value="split",
            style="Bg.TRadiobutton",
        ).pack(side=tk.LEFT)

        action_row = ttk.Frame(footer)
        action_row.pack(fill=tk.X)
        ttk.Label(action_row, textvariable=self.status_var, style="Muted.TLabel").pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.export_btn = ttk.Button(
            action_row,
            text="Xuất file GPX",
            style="Success.TButton",
            command=self.export_selected,
            state=tk.DISABLED,
        )
        self.export_btn.pack(side=tk.RIGHT)

    def start_fetch(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Thiếu link", "Vui lòng dán link Google My Maps trước.")
            return

        self.load_btn.configure(state=tk.DISABLED)
        self.export_btn.configure(state=tk.DISABLED)
        self.status_var.set("Đang tải dữ liệu bản đồ...")

        def worker() -> None:
            try:
                parsed = fetch_map_layers(url)
                self.root.after(0, lambda: self._on_fetch_success(parsed))
            except Exception as exc:
                msg = str(exc)
                self.root.after(0, lambda: self._on_fetch_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fetch_success(self, parsed: ParsedMap) -> None:
        self.parsed_map = parsed
        self.load_btn.configure(state=tk.NORMAL)
        source_label = "KML" if parsed.source == "kml" else "Viewer"
        self.map_title_var.set(f"{parsed.title} ({source_label})")
        self._populate_routes(parsed.layers)
        if parsed.layers:
            self.export_btn.configure(state=tk.NORMAL)
            self.show_preview(0)
        self.status_var.set(f"Đã tải {len(parsed.layers)} route/layer thành công.")

    def _on_fetch_error(self, error_msg: str) -> None:
        self.load_btn.configure(state=tk.NORMAL)
        self.status_var.set(f"Lỗi: {error_msg}")
        messagebox.showerror("Không thể tải bản đồ", error_msg)

    def _populate_routes(self, layers: list[MapLayer]) -> None:
        for child in self.routes_inner.winfo_children():
            child.destroy()
        self.layer_vars.clear()

        for layer in layers:
            var = tk.BooleanVar(value=False)
            self.layer_vars.append(var)

            row = tk.Frame(self.routes_inner, bg="#0f172a", padx=8, pady=6)
            row.pack(fill=tk.X, pady=2)

            cb = tk.Checkbutton(
                row,
                variable=var,
                bg="#0f172a",
                fg=self.TEXT,
                selectcolor="#1e293b",
                activebackground="#0f172a",
                activeforeground=self.TEXT,
                command=lambda idx=layer.index: self.show_preview(idx),
            )
            cb.pack(side=tk.LEFT, anchor="n")

            info = tk.Frame(row, bg="#0f172a")
            info.pack(side=tk.LEFT, fill=tk.X, expand=True)

            title_lbl = tk.Label(
                info,
                text=layer.name,
                bg="#0f172a",
                fg=self.TEXT,
                font=("Segoe UI", 10, "bold"),
                anchor="w",
                cursor="hand2",
            )
            title_lbl.pack(fill=tk.X)
            meta_lbl = tk.Label(
                info,
                text=f"{layer.total_distance_km:.2f} km • {layer.total_track_points} điểm • {len(layer.waypoints)} waypoints",
                bg="#0f172a",
                fg=self.MUTED,
                font=("Segoe UI", 8),
                anchor="w",
                cursor="hand2",
            )
            meta_lbl.pack(fill=tk.X)

            for widget in (info, title_lbl, meta_lbl):
                widget.bind("<Button-1>", lambda _e, idx=layer.index: self.show_preview(idx))

    def set_all(self, checked: bool) -> None:
        for var in self.layer_vars:
            var.set(checked)

    def show_preview(self, idx: int) -> None:
        if not self.parsed_map or idx < 0 or idx >= len(self.parsed_map.layers):
            return
        self.preview_layer_idx = idx
        layer = self.parsed_map.layers[idx]
        cp_names = [w.name for w in layer.waypoints if not (w.name.startswith("Start of ") or w.name.startswith("End of "))]
        cp_text = ", ".join(cp_names) if cp_names else "(không có waypoint)"
        self.detail_var.set(
            f"Route: {layer.name}\n"
            f"Quãng đường: {layer.total_distance_km:.2f} km ({layer.total_track_points} điểm)\n"
            f"Waypoints: {cp_text}"
        )
        self._redraw_preview()

    def _redraw_preview(self) -> None:
        self.preview_canvas.delete("all")
        if self.parsed_map is None or self.preview_layer_idx is None:
            return
        layer = self.parsed_map.layers[self.preview_layer_idx]
        w = max(100, self.preview_canvas.winfo_width())
        h = max(100, self.preview_canvas.winfo_height())
        size = float(min(w, h))
        preview = compute_layer_preview(layer, canvas_size=size, pad=16.0, max_points=250)

        off_x = (w - size) / 2.0
        off_y = (h - size) / 2.0

        for poly in preview["polylines"]:
            if len(poly) < 2:
                continue
            flat: list[float] = []
            for x, y in poly:
                flat.extend((x + off_x, y + off_y))
            self.preview_canvas.create_line(*flat, fill=self.ACCENT, width=2.2, smooth=False)

        for dot in preview["dots"]:
            cx, cy = dot["x"] + off_x, dot["y"] + off_y
            self.preview_canvas.create_oval(cx - 3.5, cy - 3.5, cx + 3.5, cy + 3.5, fill=self.WARN, outline="#020617")

    def export_selected(self) -> None:
        if not self.parsed_map:
            return
        selected = [
            self.parsed_map.layers[i]
            for i, var in enumerate(self.layer_vars)
            if var.get()
        ]
        if not selected:
            messagebox.showwarning("Chưa chọn route", "Hãy tick chọn ít nhất 1 route để xuất GPX.")
            return

        include_wpts = self.include_wpts_var.get()
        skip_auto = self.skip_auto_var.get()
        mode = self.export_mode_var.get()

        if mode == "split" and len(selected) > 1:
            target_dir = filedialog.askdirectory(title="Chọn thư mục lưu các file GPX")
            if not target_dir:
                return
            out_dir = Path(target_dir)
            written: list[str] = []
            used: set[str] = set()
            for layer in selected:
                stem = sanitize_filename(layer.name)
                fname = f"{stem}.gpx"
                n = 2
                while fname in used:
                    fname = f"{stem}_{n}.gpx"
                    n += 1
                used.add(fname)
                gpx_text = build_gpx(layer.name, [layer], include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
                (out_dir / fname).write_text(gpx_text, encoding="utf-8")
                written.append(fname)
            self.status_var.set(f"Đã xuất {len(written)} file GPX vào: {out_dir}")
            messagebox.showinfo("Hoàn tất", f"Đã xuất {len(written)} file GPX:\n" + "\n".join(written))
            return

        title = selected[0].name if len(selected) == 1 else self.parsed_map.title
        default_name = f"{sanitize_filename(title)}.gpx"
        file_path = filedialog.asksaveasfilename(
            title="Lưu file GPX",
            initialfile=default_name,
            defaultextension=".gpx",
            filetypes=[("GPX files", "*.gpx"), ("All files", "*.*")],
        )
        if not file_path:
            return

        gpx_text = build_gpx(title, selected, include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
        Path(file_path).write_text(gpx_text, encoding="utf-8")
        total_km = sum(l.total_distance_km for l in selected)
        total_pts = sum(l.total_track_points for l in selected)
        self.status_var.set(f"Đã lưu: {file_path} ({total_km:.2f} km, {total_pts} điểm)")
        messagebox.showinfo("Hoàn tất", f"Đã xuất file GPX thành công:\n{file_path}")


def main() -> None:
    root = tk.Tk()
    MyMapsDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
