#!/usr/bin/env python3
"""Desktop app for generating receipt HTML/PDF files from CSV data."""

from __future__ import annotations

import queue
import sys
import threading
import traceback
from dataclasses import dataclass
from pathlib import Path
from tkinter import BooleanVar, StringVar, Tk, filedialog, messagebox
from tkinter import ttk

from receipt_pdf_generator import (
    CSV_SUFFIXES,
    TEMPLATE_SUFFIXES,
    convert_html_to_pdf,
    create_pdf_zip,
    display_path,
    find_files,
    find_font_file,
    find_placeholders,
    inject_head_items,
    load_csv,
    open_generated,
    output_paths,
    parse_rows_spec,
    pdf_css,
    prepare_weasyprint_runtime,
    read_text_auto,
    render_template,
    unique_paths,
    values_for_row,
)


APP_TITLE = "Генератор чеков PDF"
INSTRUCTION_FILE = "receipt_generator_instruction.html"
OPEN_MODES = {
    "Открыть все PDF": "all",
    "Открыть первый PDF": "first",
    "Открыть папку output": "folder",
    "Не открывать": "none",
}


def app_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


@dataclass(frozen=True)
class GenerateJob:
    csv_path: Path
    template_path: Path
    output_dir: Path
    rows: list[tuple[int, dict[str, str]]]
    explicit_font: str | None
    name_column: str | None
    allow_html: bool
    html_only: bool
    open_mode: str
    zip_after: bool


class ReceiptGeneratorApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1450x900")
        self.root.minsize(1180, 760)

        self.base_dir = app_directory()
        self.csv_files: list[Path] = []
        self.template_files: list[Path] = []
        self.csv_display_paths: dict[str, Path] = {}
        self.template_display_paths: dict[str, Path] = {}
        self.fieldnames: list[str] = []
        self.rows: list[dict[str, str]] = []
        self.worker_queue: queue.Queue[tuple[str, str]] = queue.Queue()

        self.roots_var = StringVar(value=str(self.base_dir))
        self.csv_var = StringVar()
        self.template_var = StringVar()
        self.output_var = StringVar(value=str(self.base_dir / "output"))
        self.font_var = StringVar()
        self.row_spec_var = StringVar(value="all")
        self.name_column_var = StringVar()
        self.open_mode_var = StringVar(value="Открыть все PDF")
        self.allow_html_var = BooleanVar(value=False)
        self.html_only_var = BooleanVar(value=False)
        self.zip_after_var = BooleanVar(value=True)
        self.status_var = StringVar(value="Выберите CSV и HTML-шаблон.")
        self.pdf_status_var = StringVar(value="")
        self.placeholders_var = StringVar(value="Плейсхолдеры: не выбран шаблон")

        self._configure_style()
        self._build_ui()
        self.scan_files()
        self.refresh_pdf_status()

    def _configure_style(self) -> None:
        style = ttk.Style()
        try:
            if "flatly" in style.theme_names():
                style.theme_use("flatly")
            else:
                style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", font=("Segoe UI", 10))
        style.configure("Title.TLabel", font=("Segoe UI", 20, "bold"), foreground="#0f172a")
        style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(12, 8))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), padding=(10, 7))
        style.configure("Status.TLabel", foreground="#334155")
        style.configure("Error.TLabel", foreground="#b91c1c")
        style.configure("Ok.TLabel", foreground="#166534")
        style.configure("Treeview", rowheight=28)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text=APP_TITLE, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="CSV → HTML-шаблон → отдельные PDF в папке output",
            style="Status.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.instruction_button = ttk.Button(header, text="Инструкция", command=self.open_instruction)
        self.instruction_button.grid(row=2, column=0, sticky="w", pady=(8, 0))

        self._build_search_panel(outer)
        self._build_file_panel(outer)
        self._build_options_panel(outer)
        self._build_preview_panel(outer)
        self._build_footer(outer)

    def _build_search_panel(self, parent: ttk.Frame) -> None:
        panel = ttk.Labelframe(parent, text="Поиск файлов", style="Section.TLabelframe", padding=10)
        panel.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        panel.columnconfigure(3, weight=1)

        ttk.Label(panel, text="Папки поиска").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(panel, text="Добавить папку", command=self.add_root_folder).grid(
            row=0, column=1, padx=(8, 0), sticky="w"
        )
        ttk.Button(panel, text="Сканировать", command=self.scan_files, style="Primary.TButton").grid(
            row=0, column=2, padx=(8, 0), sticky="w"
        )
        ttk.Entry(panel, textvariable=self.roots_var, width=70).grid(
            row=0, column=3, sticky="ew", padx=(8, 0)
        )

    def _build_file_panel(self, parent: ttk.Frame) -> None:
        panel = ttk.Labelframe(parent, text="Что печатаем и на каких данных", style="Section.TLabelframe", padding=10)
        panel.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        panel.columnconfigure(2, weight=1)

        ttk.Label(panel, text="CSV").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(panel, text="Выбрать CSV", command=self.browse_csv).grid(row=0, column=1, padx=(8, 0), sticky="w")
        self.csv_combo = ttk.Combobox(panel, textvariable=self.csv_var, state="readonly", width=70)
        self.csv_combo.grid(row=0, column=2, sticky="ew", padx=(8, 0))
        self.csv_combo.bind("<<ComboboxSelected>>", lambda _event: self.load_csv_preview())

        ttk.Label(panel, text="HTML-шаблон").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Button(panel, text="Выбрать шаблон", command=self.browse_template).grid(
            row=1, column=1, padx=(8, 0), pady=(8, 0), sticky="w"
        )
        self.template_combo = ttk.Combobox(panel, textvariable=self.template_var, state="readonly", width=70)
        self.template_combo.grid(row=1, column=2, sticky="ew", padx=(8, 0), pady=(8, 0))
        self.template_combo.bind("<<ComboboxSelected>>", lambda _event: self.load_template_info())

        ttk.Label(panel, textvariable=self.placeholders_var, style="Status.TLabel").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

    def _build_options_panel(self, parent: ttk.Frame) -> None:
        panel = ttk.Labelframe(parent, text="Настройки генерации", style="Section.TLabelframe", padding=10)
        panel.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        panel.columnconfigure(3, weight=1)

        ttk.Label(panel, text="Строки").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(panel, textvariable=self.row_spec_var, width=20).grid(row=0, column=1, sticky="w")
        ttk.Label(panel, text="all, 1, 1-3, 1,4,7 или выделение").grid(
            row=0, column=2, sticky="w", padx=(8, 18)
        )

        ttk.Label(panel, text="Колонка имени").grid(row=0, column=3, sticky="w", padx=(0, 8))
        self.name_column_combo = ttk.Combobox(panel, textvariable=self.name_column_var, state="readonly", width=24)
        self.name_column_combo.grid(row=0, column=4, sticky="w")

        ttk.Label(panel, text="Папка результата").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Button(panel, text="Выбрать", command=self.browse_output).grid(
            row=1, column=1, padx=(8, 0), pady=(8, 0), sticky="w"
        )
        ttk.Button(panel, text="Открыть output", command=self.open_output_folder).grid(
            row=1, column=2, padx=(8, 0), pady=(8, 0), sticky="w"
        )
        ttk.Entry(panel, textvariable=self.output_var, width=70).grid(
            row=1, column=3, columnspan=4, sticky="ew", padx=(8, 0), pady=(8, 0)
        )

        ttk.Label(panel, text="Шрифт .ttf").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Button(panel, text="Выбрать", command=self.browse_font).grid(
            row=2, column=1, padx=(8, 0), pady=(8, 0), sticky="w"
        )
        ttk.Label(panel, textvariable=self.pdf_status_var, style="Status.TLabel").grid(
            row=2, column=2, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Entry(panel, textvariable=self.font_var, width=70).grid(
            row=2, column=3, columnspan=4, sticky="ew", padx=(8, 0), pady=(8, 0)
        )

        ttk.Checkbutton(panel, text="Разрешить HTML из CSV", variable=self.allow_html_var).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Checkbutton(panel, text="Только HTML, без PDF", variable=self.html_only_var).grid(
            row=3, column=2, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Checkbutton(panel, text="Создать ZIP с PDF", variable=self.zip_after_var).grid(
            row=3, column=4, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Label(panel, text="После генерации").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Combobox(
            panel,
            textvariable=self.open_mode_var,
            values=list(OPEN_MODES.keys()),
            state="readonly",
            width=22,
        ).grid(row=4, column=1, sticky="w", pady=(8, 0))
        ttk.Button(panel, text="Экспорт ZIP", command=self.export_zip_from_output).grid(
            row=4, column=2, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        self.generate_button = ttk.Button(
            panel,
            text="Сгенерировать HTML и PDF",
            command=self.generate,
            style="Primary.TButton",
        )
        self.generate_button.grid(row=4, column=3, sticky="w", padx=(18, 0), pady=(8, 0))

    def _build_preview_panel(self, parent: ttk.Frame) -> None:
        panel = ttk.Frame(parent)
        panel.grid(row=4, column=0, sticky="nsew", pady=(0, 6))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        parent.rowconfigure(4, weight=1)

        actions = ttk.Frame(panel)
        actions.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(actions, text="Предпросмотр CSV", style="Section.TLabelframe.Label").pack(side="left", padx=(0, 12))
        ttk.Button(actions, text="Выделить все", command=self.select_all_rows).pack(side="left")
        ttk.Button(actions, text="Снять выделение", command=self.clear_row_selection).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Предпросмотр HTML", command=self.preview_html).pack(side="left", padx=(18, 0))
        ttk.Button(actions, text="Предпросмотр PDF", command=self.preview_pdf).pack(side="left", padx=(8, 0))
        ttk.Label(actions, textvariable=self.status_var, style="Status.TLabel").pack(side="left", padx=(18, 0))

        table_frame = ttk.Frame(panel)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        self.tree = ttk.Treeview(table_frame, show="headings", selectmode="extended", height=5)
        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

    def _build_footer(self, parent: ttk.Frame) -> None:
        footer = ttk.Frame(parent)
        footer.grid(row=5, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)

        self.log_text = ttk.Label(footer, text="", style="Status.TLabel")
        self.log_text.grid(row=0, column=0, sticky="w", padx=(0, 12))

    def parse_root_paths(self) -> list[Path]:
        raw = self.roots_var.get().strip()
        parts = [item.strip().strip('"') for item in raw.replace("\n", ";").split(";") if item.strip()]
        if not parts:
            parts = [str(self.base_dir)]
        return unique_paths(Path(item).expanduser().resolve() for item in parts)

    def path_label(self, path: Path) -> str:
        for base in (self.base_dir, self.base_dir / "_internal", Path.cwd()):
            try:
                return str(path.relative_to(base))
            except ValueError:
                continue
        return str(Path(path.parent.name) / path.name)

    def display_path_map(self, paths: list[Path]) -> tuple[list[str], dict[str, Path]]:
        values: list[str] = []
        mapping: dict[str, Path] = {}
        for path in paths:
            label = self.path_label(path)
            if label in mapping and mapping[label] != path:
                label = str(path)
            values.append(label)
            mapping[label] = path
        return values, mapping

    def selected_path(self, value: str, mapping: dict[str, Path]) -> Path:
        if value in mapping:
            return mapping[value].resolve()
        return Path(value).expanduser().resolve()

    def selected_csv_path(self) -> Path:
        return self.selected_path(self.csv_var.get().strip(), self.csv_display_paths)

    def selected_template_path(self) -> Path:
        return self.selected_path(self.template_var.get().strip(), self.template_display_paths)

    def set_combo_path(
        self,
        combo: ttk.Combobox,
        variable: StringVar,
        mapping: dict[str, Path],
        path: Path,
    ) -> None:
        path = path.resolve()
        label = self.path_label(path)
        if label in mapping and mapping[label] != path:
            label = str(path)
        mapping[label] = path
        values = list(combo.cget("values"))
        if label not in values:
            combo.configure(values=[label] + values)
        variable.set(label)

    def scan_files(self) -> None:
        try:
            roots = self.parse_root_paths()
            self.csv_files = find_files(roots, CSV_SUFFIXES)
            self.template_files = find_files(roots, TEMPLATE_SUFFIXES)
            csv_values, self.csv_display_paths = self.display_path_map(self.csv_files)
            template_values, self.template_display_paths = self.display_path_map(self.template_files)
            self.csv_combo.configure(values=csv_values)
            self.template_combo.configure(values=template_values)

            current_csv = self.selected_csv_path() if self.csv_var.get().strip() else None
            if self.csv_files and (current_csv not in self.csv_files):
                self.set_combo_path(self.csv_combo, self.csv_var, self.csv_display_paths, self.csv_files[0])
                self.load_csv_preview()
            current_template = self.selected_template_path() if self.template_var.get().strip() else None
            if self.template_files and (current_template not in self.template_files):
                self.set_combo_path(
                    self.template_combo,
                    self.template_var,
                    self.template_display_paths,
                    self.preferred_template_file(),
                )
                self.load_template_info()

            self.status_var.set(
                f"Найдено CSV: {len(self.csv_files)}, HTML-шаблонов: {len(self.template_files)}"
            )
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось просканировать папки:\n{exc}")

    def preferred_template_file(self) -> Path:
        for path in self.template_files:
            if "template" in path.stem.lower() or "шаблон" in path.stem.lower():
                return path
        for path in self.template_files:
            try:
                template = read_text_auto(path, "auto")
            except Exception:
                continue
            if find_placeholders(template.text):
                return path
        return self.template_files[0]

    def add_root_folder(self) -> None:
        folder = filedialog.askdirectory(title="Добавить папку поиска")
        if not folder:
            return
        current = self.roots_var.get().strip()
        self.roots_var.set(f"{current}; {folder}" if current else folder)
        self.scan_files()

    def browse_csv(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if path:
            self.set_combo_path(self.csv_combo, self.csv_var, self.csv_display_paths, Path(path))
            self.load_csv_preview()

    def browse_template(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите HTML-шаблон",
            filetypes=[("HTML files", "*.html *.htm"), ("All files", "*.*")],
        )
        if path:
            self.set_combo_path(self.template_combo, self.template_var, self.template_display_paths, Path(path))
            self.load_template_info()

    def browse_output(self) -> None:
        folder = filedialog.askdirectory(title="Выберите папку результата")
        if folder:
            self.output_var.set(folder)

    def browse_font(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите шрифт Roboto или Liberation Sans",
            filetypes=[("TrueType fonts", "*.ttf"), ("All files", "*.*")],
        )
        if path:
            self.font_var.set(path)

    def refresh_pdf_status(self) -> None:
        try:
            prepare_weasyprint_runtime()
            import weasyprint  # noqa: F401
        except Exception:
            self.pdf_status_var.set("WeasyPrint не готов")
            return
        self.pdf_status_var.set("WeasyPrint готов")

    def load_csv_preview(self) -> None:
        path_text = self.csv_var.get().strip()
        if not path_text:
            return
        try:
            csv_path = self.selected_csv_path()
            fieldnames, rows, encoding = load_csv(csv_path, "auto", None)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось прочитать CSV:\n{exc}")
            return

        self.fieldnames = fieldnames
        self.rows = rows
        self.name_column_combo.configure(values=[""] + fieldnames)
        if not self.name_column_var.get() and fieldnames:
            self.name_column_var.set(fieldnames[0])
        self.render_table()
        self.status_var.set(f"CSV: {display_path(csv_path, self.base_dir)}; строк: {len(rows)}; {encoding}")

    def load_template_info(self) -> None:
        path_text = self.template_var.get().strip()
        if not path_text:
            return
        try:
            template = read_text_auto(self.selected_template_path(), "auto")
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось прочитать шаблон:\n{exc}")
            return
        placeholders = sorted(find_placeholders(template.text))
        if placeholders:
            shown = ", ".join(placeholders[:14])
            if len(placeholders) > 14:
                shown += f" ... ещё {len(placeholders) - 14}"
            self.placeholders_var.set(f"Плейсхолдеры: {shown}")
        else:
            self.placeholders_var.set("Плейсхолдеры не найдены. Проверьте шаблон.")

    def render_table(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.tree.configure(columns=self.fieldnames)
        for column in self.fieldnames:
            self.tree.heading(column, text=column)
            width = max(120, min(260, len(column) * 11 + 40))
            self.tree.column(column, width=width, minwidth=80, stretch=True, anchor="center")

        for index, row in enumerate(self.rows):
            values = [row.get(column, "") for column in self.fieldnames]
            self.tree.insert("", "end", iid=str(index), values=values)

    def select_all_rows(self) -> None:
        self.tree.selection_set(self.tree.get_children())
        self.row_spec_var.set("all")
        self.status_var.set(f"Выделено строк: {len(self.tree.selection())}")

    def clear_row_selection(self) -> None:
        self.tree.selection_remove(self.tree.selection())
        self.row_spec_var.set("")
        self.status_var.set("Выделение снято. Чтобы печатать все строки, впишите all.")

    def selected_row_indexes(self) -> list[int]:
        spec = self.row_spec_var.get().strip()
        if spec:
            return parse_rows_spec(spec, len(self.rows))
        selected = [int(item) for item in self.tree.selection()]
        if selected:
            return selected
        return []

    def validate_before_generate(self) -> tuple[Path, Path, Path, list[int]] | None:
        if not self.csv_var.get().strip():
            messagebox.showwarning(APP_TITLE, "Выберите CSV-файл с данными.")
            return None
        if not self.template_var.get().strip():
            messagebox.showwarning(APP_TITLE, "Выберите HTML-шаблон чека.")
            return None
        if not self.rows:
            messagebox.showwarning(APP_TITLE, "CSV не загружен или в нём нет строк.")
            return None
        try:
            row_indexes = self.selected_row_indexes()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось разобрать строки:\n{exc}")
            return None
        if not row_indexes:
            messagebox.showwarning(APP_TITLE, "Не выбрано ни одной строки.")
            return None
        if not self.html_only_var.get():
            try:
                prepare_weasyprint_runtime()
                import weasyprint  # noqa: F401
            except Exception:
                messagebox.showerror(
                    APP_TITLE,
                    "WeasyPrint установлен, но не удалось загрузить PDF-runtime.\n"
                    "Проверьте установку WeasyPrint и нативных библиотек GTK/Pango.",
                )
                return None
        return (
            self.selected_csv_path(),
            self.selected_template_path(),
            Path(self.output_var.get()).resolve(),
            row_indexes,
        )

    def generate(self) -> None:
        validated = self.validate_before_generate()
        if not validated:
            return
        csv_path, template_path, output_dir, row_indexes = validated
        job = GenerateJob(
            csv_path=csv_path,
            template_path=template_path,
            output_dir=output_dir,
            rows=[(row_index + 1, dict(self.rows[row_index])) for row_index in row_indexes],
            explicit_font=self.font_var.get().strip() or None,
            name_column=self.name_column_var.get().strip() or None,
            allow_html=self.allow_html_var.get(),
            html_only=self.html_only_var.get(),
            open_mode=OPEN_MODES[self.open_mode_var.get()],
            zip_after=self.zip_after_var.get(),
        )

        self.generate_button.configure(state="disabled")
        self.status_var.set("Генерирую файлы...")
        self.log_text.configure(text="")

        worker = threading.Thread(
            target=self.generate_worker,
            args=(job,),
            daemon=True,
        )
        worker.start()
        self.root.after(120, self.poll_worker_queue)

    def generate_worker(
        self,
        job: GenerateJob,
    ) -> None:
        try:
            template_file = read_text_auto(job.template_path, "auto")
            job.output_dir.mkdir(parents=True, exist_ok=True)
            (job.output_dir / "html").mkdir(parents=True, exist_ok=True)

            font_file = find_font_file(
                job.explicit_font,
                [self.base_dir, job.csv_path.parent, job.template_path.parent, job.output_dir],
            )
            css_text = pdf_css(font_file)

            html_paths: list[Path] = []
            pdf_paths: list[Path] = []
            zip_path: Path | None = None

            for row_number, row in job.rows:
                values = values_for_row(row, row_number, job.csv_path, job.template_path)
                rendered = render_template(template_file.text, values, job.allow_html)
                rendered = inject_head_items(rendered, job.template_path.parent, css_text)
                html_path, pdf_path = output_paths(
                    job.output_dir, job.csv_path, job.template_path, row, row_number, job.name_column
                )
                html_path.parent.mkdir(parents=True, exist_ok=True)
                html_path.write_text(rendered, encoding="utf-8")
                html_paths.append(html_path)

                if not job.html_only:
                    convert_html_to_pdf(rendered, pdf_path, job.template_path.parent)
                    pdf_paths.append(pdf_path)

            if not job.html_only:
                if job.zip_after and pdf_paths:
                    zip_path = create_pdf_zip(
                        pdf_paths,
                        job.output_dir,
                        prefix=f"{job.template_path.stem}_{job.csv_path.stem}",
                    )
                if job.open_mode == "folder":
                    open_generated(job.output_dir)
                elif job.open_mode == "first" and pdf_paths:
                    open_generated(pdf_paths[0])
                elif job.open_mode == "all":
                    for pdf_path in pdf_paths:
                        open_generated(pdf_path)

            summary = f"Создано HTML: {len(html_paths)}"
            if job.html_only:
                summary += f". Папка: {job.output_dir}"
            else:
                summary += f", PDF: {len(pdf_paths)}. Папка: {job.output_dir}"
                if zip_path:
                    summary += f". ZIP: {zip_path.name}"
            self.worker_queue.put(("done", summary))
        except Exception:
            self.worker_queue.put(("error", traceback.format_exc()))

    def poll_worker_queue(self) -> None:
        try:
            kind, message = self.worker_queue.get_nowait()
        except queue.Empty:
            self.root.after(120, self.poll_worker_queue)
            return

        self.generate_button.configure(state="normal")
        if kind == "done":
            self.status_var.set(message)
            self.log_text.configure(text="Готово")
            messagebox.showinfo(APP_TITLE, message)
        else:
            self.status_var.set("Ошибка генерации.")
            self.log_text.configure(text="Ошибка")
            messagebox.showerror(APP_TITLE, message)

    def open_output_folder(self) -> None:
        output_dir = Path(self.output_var.get()).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        open_generated(output_dir)

    def instruction_path(self) -> Path | None:
        candidates = [
            self.base_dir / INSTRUCTION_FILE,
            self.base_dir / "_internal" / INSTRUCTION_FILE,
            Path(__file__).resolve().parent / INSTRUCTION_FILE,
        ]
        for path in candidates:
            if path.exists():
                return path
        return None

    def open_instruction(self) -> None:
        instruction_path = self.instruction_path()
        if instruction_path:
            if open_generated(instruction_path):
                self.status_var.set(f"Открыта инструкция: {instruction_path.name}")
            else:
                messagebox.showerror(
                    APP_TITLE,
                    f"Не удалось открыть HTML-инструкцию автоматически.\nФайл находится здесь:\n{instruction_path}",
                )
        else:
            messagebox.showinfo(APP_TITLE, "HTML-инструкция пока не найдена рядом с приложением.")

    def open_readme(self) -> None:
        self.open_instruction()

    def export_zip_from_output(self) -> None:
        output_dir = Path(self.output_var.get()).resolve()
        pdf_paths = sorted(output_dir.glob("*.pdf"))
        if not pdf_paths:
            messagebox.showwarning(APP_TITLE, "В папке output нет PDF-файлов для ZIP-архива.")
            return
        try:
            zip_path = create_pdf_zip(pdf_paths, output_dir, prefix="all_output_pdfs")
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось создать ZIP:\n{exc}")
            return
        self.status_var.set(f"ZIP создан: {zip_path.name}")
        messagebox.showinfo(APP_TITLE, f"ZIP создан:\n{zip_path}")
        open_generated(output_dir)

    def first_preview_row_index(self) -> int | None:
        try:
            selected = self.selected_row_indexes()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось разобрать строки:\n{exc}")
            return None
        if selected:
            return selected[0]
        if self.rows:
            return 0
        messagebox.showwarning(APP_TITLE, "Сначала выберите CSV с данными.")
        return None

    def render_preview_file(self, *, as_pdf: bool) -> Path | None:
        if not self.template_var.get().strip():
            messagebox.showwarning(APP_TITLE, "Сначала выберите HTML-шаблон.")
            return None
        row_index = self.first_preview_row_index()
        if row_index is None:
            return None

        try:
            csv_path = self.selected_csv_path()
            template_path = self.selected_template_path()
            output_dir = Path(self.output_var.get()).resolve() / "preview"
            output_dir.mkdir(parents=True, exist_ok=True)
            template_file = read_text_auto(template_path, "auto")
            row_number = row_index + 1
            row = dict(self.rows[row_index])
            font_file = find_font_file(
                self.font_var.get().strip() or None,
                [self.base_dir, csv_path.parent, template_path.parent, output_dir],
            )
            values = values_for_row(row, row_number, csv_path, template_path)
            rendered = render_template(template_file.text, values, self.allow_html_var.get())
            rendered = inject_head_items(rendered, template_path.parent, pdf_css(font_file))
            html_path = output_dir / f"preview_row_{row_number:03d}.html"
            html_path.write_text(rendered, encoding="utf-8")
            if not as_pdf:
                return html_path
            pdf_path = output_dir / f"preview_row_{row_number:03d}.pdf"
            convert_html_to_pdf(rendered, pdf_path, template_path.parent)
            return pdf_path
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось создать предпросмотр:\n{exc}")
            return None

    def preview_html(self) -> None:
        preview_path = self.render_preview_file(as_pdf=False)
        if preview_path:
            self.status_var.set(f"HTML предпросмотр: {preview_path.name}")
            open_generated(preview_path)

    def preview_pdf(self) -> None:
        preview_path = self.render_preview_file(as_pdf=True)
        if preview_path:
            self.status_var.set(f"PDF предпросмотр: {preview_path.name}")
            open_generated(preview_path)


def main() -> int:
    if "--smoke" in sys.argv:
        from receipt_pdf_generator import main as generator_main

        return generator_main(
            [
                "--data",
                "sample_data/receipts_test_batch.csv",
                "--template",
                "sample_templates/receipt_template.html",
                "--rows",
                "1",
                "--output",
                str(Path("output") / "smoke_app"),
                "--zip",
                "--no-open",
            ]
        )

    try:
        import ttkbootstrap

        root = ttkbootstrap.Window(themename="flatly")
    except Exception:
        root = Tk()
    app = ReceiptGeneratorApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
