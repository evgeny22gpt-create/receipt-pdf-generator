#!/usr/bin/env python3
"""Generate receipt HTML/PDF files from CSV rows and an HTML template.

The script intentionally uses only the Python standard library for file
discovery, CSV parsing, placeholder rendering, and opening generated files.
PDF conversion is the only external step and uses WeasyPrint.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import csv
import datetime as dt
import html as html_lib
import io
import os
import platform
import re
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Sequence


CSV_SUFFIXES = {".csv"}
TEMPLATE_SUFFIXES = {".html", ".htm"}
SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
    "output",
    "venv",
}
AUTO_ENCODINGS = ("utf-8-sig", "utf-8", "cp1251")
DEFAULT_NAME_COLUMNS = (
    "id",
    "ID",
    "receipt_id",
    "check_id",
    "номер",
    "Номер",
    "№",
    "чек",
    "Чек",
    "name",
    "Name",
    "название",
    "Название",
)
WEASYPRINT_DLL_DIRS = (
    Path(r"C:\Program Files\Tesseract-OCR"),
)
WEASYPRINT_FONTCONFIG_FILE = Path(r"C:\Program Files\Tesseract-OCR\etc\fonts\fonts.conf")
_WEASYPRINT_DLL_HANDLES: list[object] = []
_WEASYPRINT_RUNTIME_READY = False
_NATIVE_STDERR_DEVNULL: object | None = None
_NATIVE_STDERR_SAVED_FD: int | None = None
_NATIVE_STDERR_ATEXIT_REGISTERED = False

PLACEHOLDER_PATTERNS = (
    re.compile(r"\{\{\{\s*([^{}]+?)\s*\}\}\}"),
    re.compile(r"\{\{\s*([^{}]+?)\s*\}\}"),
    re.compile(r"\$\{\s*([^{}]+?)\s*\}"),
    re.compile(r"\{([^{}\n:;]+?)\}"),
)


@dataclass(frozen=True)
class TextFile:
    path: Path
    encoding: str
    text: str


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Создаёт HTML и PDF чеки из CSV и HTML-шаблона. "
            "Если пути не указаны, сканирует папки и предлагает быстрый выбор."
        )
    )
    parser.add_argument("--data", help="Путь к CSV-файлу с данными.")
    parser.add_argument("--template", help="Путь к HTML-шаблону с плейсхолдерами.")
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        help="Корневая папка для поиска CSV и HTML. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--data-dir",
        action="append",
        default=[],
        help="Папка для поиска CSV. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--template-dir",
        action="append",
        default=[],
        help="Папка для поиска HTML-шаблонов. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--output",
        default="output",
        help="Папка для результата. По умолчанию: output.",
    )
    parser.add_argument(
        "--rows",
        help="Какие строки CSV печатать: all, 1, 1-3, 1,4,7. По умолчанию спросит в консоли.",
    )
    parser.add_argument(
        "--name-column",
        help="Колонка CSV, значение которой использовать в имени HTML/PDF.",
    )
    parser.add_argument(
        "--delimiter",
        help="Разделитель CSV. Если не указан, определяется автоматически.",
    )
    parser.add_argument(
        "--encoding",
        default="auto",
        help="Кодировка CSV и HTML. По умолчанию auto: utf-8-sig, utf-8, cp1251.",
    )
    parser.add_argument(
        "--font-file",
        help="Путь к .ttf-шрифту Roboto или Liberation Sans. Если не указан, скрипт ищет сам.",
    )
    parser.add_argument(
        "--allow-html",
        action="store_true",
        help="Не экранировать значения из CSV при подстановке в HTML.",
    )
    parser.add_argument(
        "--html-only",
        action="store_true",
        help="Создать только HTML, без PDF-конвертации.",
    )
    parser.add_argument(
        "--open",
        dest="open_mode",
        choices=("all", "first", "folder", "none"),
        default="all",
        help="Что открыть после генерации PDF: all, first, folder, none. По умолчанию all.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Не открывать PDF после генерации.",
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        help="После генерации упаковать созданные PDF в ZIP-архив.",
    )
    parser.add_argument(
        "--show-pdf-warnings",
        action="store_true",
        help="Показывать нативные предупреждения WeasyPrint/fontconfig в консоли.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Только показать найденные CSV и HTML-шаблоны.",
    )
    return parser.parse_args(argv)


def expand_path(value: str | Path) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()


def unique_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[Path] = set()
    result: list[Path] = []
    for path in paths:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        result.append(resolved)
    return result


def find_files(roots: Sequence[Path], suffixes: set[str]) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        if root.is_file() and root.suffix.lower() in suffixes:
            found.append(root)
            continue
        if not root.exists() or not root.is_dir():
            continue
        for current_root, dir_names, file_names in os.walk(root):
            dir_names[:] = [
                name for name in dir_names if name not in SKIP_DIRS and not name.startswith(".")
            ]
            current_path = Path(current_root)
            for file_name in file_names:
                path = current_path / file_name
                if path.suffix.lower() in suffixes:
                    found.append(path.resolve())
    return sorted(unique_paths(found), key=lambda item: (-item.stat().st_mtime, str(item).lower()))


def read_text_auto(path: Path, encoding: str) -> TextFile:
    encodings = (encoding,) if encoding != "auto" else AUTO_ENCODINGS
    last_error: UnicodeDecodeError | None = None
    for candidate in encodings:
        try:
            return TextFile(path=path, encoding=candidate, text=path.read_text(encoding=candidate))
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error:
        raise UnicodeError(f"Не удалось прочитать {path} в кодировках: {', '.join(encodings)}") from last_error
    raise FileNotFoundError(path)


def display_path(path: Path, base: Path | None = None) -> str:
    base = base or Path.cwd()
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def print_candidates(title: str, candidates: Sequence[Path]) -> None:
    print(f"\n{title}:")
    if not candidates:
        print("  не найдено")
        return
    for index, path in enumerate(candidates, start=1):
        modified = dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        size_kb = max(1, path.stat().st_size // 1024)
        print(f"  {index:>2}. {display_path(path)}  ({size_kb} KB, {modified})")


def choose_file(candidates: Sequence[Path], title: str) -> Path:
    if not candidates:
        raise SystemExit(f"{title}: подходящие файлы не найдены.")
    if len(candidates) == 1:
        print(f"{title}: выбран единственный файл {display_path(candidates[0])}")
        return candidates[0]
    if not sys.stdin.isatty():
        raise SystemExit(
            f"{title}: найдено несколько файлов. Запустите в терминале или укажите путь через аргументы."
        )

    while True:
        print_candidates(title, candidates)
        value = input("Введите номер, часть имени или полный путь: ").strip().strip('"')
        if not value:
            continue
        if value.isdigit():
            index = int(value)
            if 1 <= index <= len(candidates):
                return candidates[index - 1]
        direct_path = expand_path(value)
        if direct_path.exists():
            return direct_path
        matches = [path for path in candidates if value.lower() in str(path).lower()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            print("Нашлось несколько совпадений, уточните:")
            candidates = matches
            continue
        print("Не смог найти такой файл. Попробуйте номер из списка или часть имени.")


def load_csv(path: Path, encoding: str, delimiter: str | None) -> tuple[list[str], list[dict[str, str]], str]:
    csv_file = read_text_auto(path, encoding)
    text = csv_file.text
    if delimiter:
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    else:
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)

    if not reader.fieldnames:
        raise SystemExit(f"В CSV нет заголовков колонок: {path}")

    fieldnames = [name.strip() if name else "" for name in reader.fieldnames]
    rows: list[dict[str, str]] = []
    for row in reader:
        normalized: dict[str, str] = {}
        for raw_key, raw_value in row.items():
            if raw_key is None:
                continue
            key = raw_key.strip()
            normalized[key] = "" if raw_value is None else str(raw_value).strip()
        if any(value for value in normalized.values()):
            rows.append(normalized)

    if not rows:
        raise SystemExit(f"В CSV нет строк с данными: {path}")

    return fieldnames, rows, csv_file.encoding


def row_preview(row: dict[str, str], fieldnames: Sequence[str], name_column: str | None) -> str:
    preferred: list[str] = []
    if name_column and name_column in row:
        preferred.append(name_column)
    preferred.extend(key for key in DEFAULT_NAME_COLUMNS if key in row and key not in preferred)
    preferred.extend(key for key in fieldnames if key in row and key not in preferred)

    parts: list[str] = []
    for key in preferred[:4]:
        value = row.get(key, "")
        if value:
            compact = re.sub(r"\s+", " ", value)
            if len(compact) > 36:
                compact = compact[:33] + "..."
            parts.append(f"{key}={compact}")
    return "; ".join(parts) or "(пустое превью)"


def parse_rows_spec(spec: str, row_count: int) -> list[int]:
    spec = spec.strip().lower()
    if spec in {"", "all", "*", "все"}:
        return list(range(row_count))

    indexes: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            if not start_text.isdigit() or not end_text.isdigit():
                raise SystemExit(f"Некорректный диапазон строк: {part}")
            start = int(start_text)
            end = int(end_text)
            if start > end:
                start, end = end, start
            indexes.extend(range(start - 1, end))
            continue
        if not part.isdigit():
            raise SystemExit(f"Некорректный номер строки: {part}")
        indexes.append(int(part) - 1)

    unique: list[int] = []
    seen: set[int] = set()
    for index in indexes:
        if index < 0 or index >= row_count:
            raise SystemExit(f"Строка {index + 1} вне диапазона 1-{row_count}")
        if index not in seen:
            seen.add(index)
            unique.append(index)
    return unique


def choose_rows(
    rows: Sequence[dict[str, str]],
    fieldnames: Sequence[str],
    spec: str | None,
    name_column: str | None,
) -> list[int]:
    if spec is not None:
        return parse_rows_spec(spec, len(rows))
    if not sys.stdin.isatty():
        return list(range(len(rows)))

    print("\nДанные CSV:")
    print("  Колонки: " + ", ".join(fieldnames))
    preview_limit = min(20, len(rows))
    for index, row in enumerate(rows[:preview_limit], start=1):
        print(f"  {index:>2}. {row_preview(row, fieldnames, name_column)}")
    if len(rows) > preview_limit:
        print(f"  ... ещё {len(rows) - preview_limit} строк")

    value = input("\nКакие строки печатать? all, 1, 1-3, 1,4,7 [all]: ").strip() or "all"
    return parse_rows_spec(value, len(rows))


def add_value_aliases(row: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, value in row.items():
        values[key] = value
        stripped = key.strip()
        if stripped:
            values[stripped] = value
    return values


def values_for_row(
    row: dict[str, str],
    row_number: int,
    csv_path: Path,
    template_path: Path,
) -> dict[str, str]:
    values = add_value_aliases(row)
    values.update(
        {
            "row_number": str(row_number),
            "csv_file": csv_path.name,
            "template_file": template_path.name,
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    return values


def render_template(template_text: str, values: dict[str, str], allow_html: bool) -> str:
    raw_values = {key: "" if value is None else str(value) for key, value in values.items()}
    escaped_values = {
        key: html_lib.escape(value, quote=True) for key, value in raw_values.items()
    }
    safe_values = raw_values if allow_html else escaped_values

    def replace_raw(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return raw_values.get(key, match.group(0))

    def replace_safe(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return safe_values.get(key, match.group(0))

    rendered = PLACEHOLDER_PATTERNS[0].sub(replace_raw, template_text)
    for pattern in PLACEHOLDER_PATTERNS[1:]:
        rendered = pattern.sub(replace_safe, rendered)
    return rendered


def find_placeholders(template_text: str) -> set[str]:
    placeholders: set[str] = set()
    for pattern in PLACEHOLDER_PATTERNS:
        for match in pattern.finditer(template_text):
            placeholders.add(match.group(1).strip())
    return placeholders


def sanitize_filename(value: str, fallback: str) -> str:
    value = re.sub(r"\s+", "_", value.strip())
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = value.strip(" ._")
    if not value:
        return fallback
    return value[:90]


def choose_name_value(row: dict[str, str], name_column: str | None, row_number: int) -> str:
    if name_column and row.get(name_column):
        return row[name_column]
    for key in DEFAULT_NAME_COLUMNS:
        if row.get(key):
            return row[key]
    return f"row_{row_number:03d}"


def output_paths(
    output_dir: Path,
    csv_path: Path,
    template_path: Path,
    row: dict[str, str],
    row_number: int,
    name_column: str | None,
) -> tuple[Path, Path]:
    name_value = choose_name_value(row, name_column, row_number)
    name_part = sanitize_filename(name_value, f"row_{row_number:03d}")
    prefix = sanitize_filename(f"{template_path.stem}_{csv_path.stem}", "receipt")
    base_name = f"{prefix}_{row_number:03d}_{name_part}"
    html_path = output_dir / "html" / f"{base_name}.html"
    pdf_path = output_dir / f"{base_name}.pdf"
    return html_path, pdf_path


def font_search_dirs(search_roots: Sequence[Path]) -> list[Path]:
    dirs: list[Path] = []
    for root in search_roots:
        dirs.extend([root / "fonts", root / "Fonts"])

    if platform.system() == "Windows":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(windir) / "Fonts")
        jetbrains_root = Path(r"C:\Program Files\JetBrains")
        if jetbrains_root.exists():
            dirs.extend(path for path in jetbrains_root.glob(r"*\jbr\lib\fonts") if path.exists())
    elif platform.system() == "Darwin":
        dirs.extend(
            [
                Path("/Library/Fonts"),
                Path.home() / "Library" / "Fonts",
                Path("/System/Library/Fonts"),
                Path("/System/Library/Fonts/Supplemental"),
            ]
        )
    else:
        dirs.extend(
            [
                Path("/usr/share/fonts"),
                Path("/usr/local/share/fonts"),
                Path.home() / ".fonts",
                Path.home() / ".local" / "share" / "fonts",
            ]
        )
    return unique_paths(path for path in dirs if path.exists())


def find_font_file(explicit_font: str | None, search_roots: Sequence[Path]) -> Path | None:
    if explicit_font:
        path = expand_path(explicit_font)
        if not path.exists():
            raise SystemExit(f"Шрифт не найден: {path}")
        return path

    preferred_names = {
        "roboto-regular.ttf",
        "roboto.ttf",
        "roboto-medium.ttf",
        "roboto-light.ttf",
        "liberationsans-regular.ttf",
        "liberation sans regular.ttf",
        "liberationsans.ttf",
    }
    for directory in font_search_dirs(search_roots):
        for path in directory.rglob("*"):
            if path.is_file() and path.name.lower() in preferred_names:
                return path.resolve()
    return None


def local_fontconfig_file() -> Path:
    base_dir = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "ReceiptGenerator" / "fontconfig"
    cache_dir = base_dir / "cache"
    font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    base_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    config_path = base_dir / "fonts.conf"
    config_text = (
        '<?xml version="1.0"?>\n'
        "<fontconfig>\n"
        f"  <dir>{html_lib.escape(font_dir.as_posix(), quote=False)}</dir>\n"
        f"  <cachedir>{html_lib.escape(cache_dir.as_posix(), quote=False)}</cachedir>\n"
        "</fontconfig>\n"
    )
    if not config_path.exists() or config_path.read_text(encoding="utf-8") != config_text:
        config_path.write_text(config_text, encoding="utf-8")
    return config_path


def pdf_css(font_file: Path | None) -> str:
    font_face = ""
    family = '"Roboto", "Liberation Sans", Arial, sans-serif'
    if font_file:
        family = '"ReceiptFont", "Roboto", "Liberation Sans", Arial, sans-serif'
        font_face = (
            "@font-face {\n"
            '  font-family: "ReceiptFont";\n'
            f'  src: url("{font_file.as_uri()}") format("truetype");\n'
            "  font-weight: 400;\n"
            "  font-style: normal;\n"
            "}\n"
        )

    return (
        font_face
        + f"""
@page {{
  size: A4;
  margin: 14mm;
}}

html, body {{
  font-family: {family};
  color: #111827;
  font-size: 12px;
  line-height: 1.35;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}}

th,
td {{
  border: 1px solid #9ca3af;
  padding: 6px 8px;
  text-align: center;
  vertical-align: middle;
  overflow-wrap: anywhere;
  word-break: break-word;
  hyphens: auto;
}}

thead th {{
  background: #f3f4f6;
  font-weight: 700;
}}
"""
    ).strip()


def inject_head_items(html_text: str, template_dir: Path, css_text: str) -> str:
    template_base = template_dir.resolve().as_uri().rstrip("/") + "/"
    injections = (
        '<meta charset="utf-8">\n'
        f'<base href="{html_lib.escape(template_base, quote=True)}">\n'
        f"<style>\n{css_text}\n</style>"
    )

    if re.search(r"</head\s*>", html_text, flags=re.IGNORECASE):
        return re.sub(
            r"</head\s*>",
            injections + "\n</head>",
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
    if re.search(r"<html\b[^>]*>", html_text, flags=re.IGNORECASE):
        return re.sub(
            r"(<html\b[^>]*>)",
            "\\1\n<head>\n" + injections + "\n</head>",
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
    if re.search(r"<body\b[^>]*>", html_text, flags=re.IGNORECASE):
        return re.sub(
            r"(<body\b[^>]*>)",
            "<head>\n" + injections + "\n</head>\n\\1",
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
    return (
        "<!doctype html>\n"
        "<html>\n"
        "<head>\n"
        f"{injections}\n"
        "</head>\n"
        "<body>\n"
        f"{html_text}\n"
        "</body>\n"
        "</html>\n"
    )


def prepare_weasyprint_runtime() -> None:
    global _WEASYPRINT_RUNTIME_READY
    if _WEASYPRINT_RUNTIME_READY:
        return

    if platform.system() != "Windows":
        _WEASYPRINT_RUNTIME_READY = True
        return

    fontconfig_file = WEASYPRINT_FONTCONFIG_FILE if WEASYPRINT_FONTCONFIG_FILE.exists() else local_fontconfig_file()
    os.environ["FONTCONFIG_FILE"] = str(fontconfig_file)
    os.environ["FONTCONFIG_PATH"] = str(fontconfig_file.parent)

    existing_path = os.environ.get("PATH", "")
    path_parts = existing_path.split(os.pathsep) if existing_path else []
    for directory in WEASYPRINT_DLL_DIRS:
        if not directory.exists():
            continue
        directory_text = str(directory)
        if directory_text not in path_parts:
            os.environ["PATH"] = directory_text + os.pathsep + os.environ.get("PATH", "")
            path_parts.insert(0, directory_text)
        if hasattr(os, "add_dll_directory"):
            handle = os.add_dll_directory(directory_text)
            _WEASYPRINT_DLL_HANDLES.append(handle)

    silence_native_stderr_at_exit()
    _WEASYPRINT_RUNTIME_READY = True


@contextlib.contextmanager
def suppress_native_stderr(enabled: bool = True) -> Iterator[None]:
    if not enabled:
        yield
        return

    try:
        stderr_fd = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        yield
        return

    saved_fd = os.dup(stderr_fd)
    try:
        with open(os.devnull, "w", encoding="utf-8") as devnull:
            os.dup2(devnull.fileno(), stderr_fd)
            yield
    finally:
        os.dup2(saved_fd, stderr_fd)
        os.close(saved_fd)


def silence_native_stderr_for_process() -> None:
    global _NATIVE_STDERR_DEVNULL, _NATIVE_STDERR_SAVED_FD
    if _NATIVE_STDERR_DEVNULL is not None:
        return
    try:
        stderr_fd = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return
    _NATIVE_STDERR_SAVED_FD = os.dup(stderr_fd)
    _NATIVE_STDERR_DEVNULL = open(os.devnull, "w", encoding="utf-8")
    os.dup2(_NATIVE_STDERR_DEVNULL.fileno(), stderr_fd)


def silence_native_stderr_at_exit() -> None:
    global _NATIVE_STDERR_ATEXIT_REGISTERED
    if _NATIVE_STDERR_ATEXIT_REGISTERED:
        return
    atexit.register(silence_native_stderr_for_process)
    _NATIVE_STDERR_ATEXIT_REGISTERED = True


def convert_html_to_pdf(
    html_text: str,
    pdf_path: Path,
    base_dir: Path,
    *,
    show_warnings: bool = False,
) -> None:
    prepare_weasyprint_runtime()
    if not show_warnings:
        silence_native_stderr_at_exit()
    with suppress_native_stderr(enabled=not show_warnings):
        try:
            from weasyprint import HTML
        except Exception as exc:
            raise SystemExit(
                "Не удалось загрузить WeasyPrint или его PDF-runtime. "
                "Установите WeasyPrint и проверьте GTK/Pango DLL на Windows."
            ) from exc

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        HTML(string=html_text, base_url=str(base_dir)).write_pdf(str(pdf_path))


def create_pdf_zip(pdf_paths: Sequence[Path], output_dir: Path, prefix: str = "pdf_export") -> Path:
    existing_paths = [path for path in pdf_paths if path.exists() and path.suffix.lower() == ".pdf"]
    if not existing_paths:
        raise ValueError("Нет PDF-файлов для ZIP-архива.")

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = output_dir / f"{prefix}_{timestamp}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        used_names: set[str] = set()
        for index, pdf_path in enumerate(existing_paths, start=1):
            archive_name = pdf_path.name
            if archive_name in used_names:
                archive_name = f"{index:03d}_{archive_name}"
            used_names.add(archive_name)
            archive.write(pdf_path, archive_name)
    return zip_path


def open_file_uri(uri: str) -> bool:
    try:
        if platform.system() == "Windows":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["cmd", "/c", "start", "", uri], creationflags=creation_flags)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", uri])
        else:
            subprocess.Popen(["xdg-open", uri])
        return True
    except Exception:
        try:
            import webbrowser

            return bool(webbrowser.open_new_tab(uri))
        except Exception:
            return False


def open_generated(path: Path) -> bool:
    resolved = path.resolve()
    if resolved.suffix.lower() in {".html", ".htm"}:
        return open_file_uri(resolved.as_uri())

    try:
        if platform.system() == "Windows":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(resolved)])
        else:
            subprocess.Popen(["xdg-open", str(resolved)])
        return True
    except Exception:
        import webbrowser

        return bool(webbrowser.open(resolved.as_uri()))


def warn_about_placeholders(template_text: str, fieldnames: Sequence[str]) -> None:
    placeholders = find_placeholders(template_text)
    known = set(fieldnames) | {"row_number", "csv_file", "template_file", "generated_at"}
    missing = sorted(item for item in placeholders if item not in known)
    if missing:
        print("\nПредупреждение: в шаблоне есть плейсхолдеры без колонок CSV:")
        print("  " + ", ".join(missing[:20]))
        if len(missing) > 20:
            print(f"  ... ещё {len(missing) - 20}")
        print("Они останутся в HTML без изменений.")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if not args.show_pdf_warnings:
        silence_native_stderr_for_process()
    cwd = Path.cwd()

    common_roots = unique_paths([expand_path(path) for path in args.root] or [cwd])
    data_roots = unique_paths([expand_path(path) for path in args.data_dir] or common_roots)
    template_roots = unique_paths([expand_path(path) for path in args.template_dir] or common_roots)

    csv_candidates = find_files(data_roots, CSV_SUFFIXES)
    template_candidates = find_files(template_roots, TEMPLATE_SUFFIXES)

    if args.list:
        print_candidates("CSV-файлы", csv_candidates)
        print_candidates("HTML-шаблоны", template_candidates)
        return 0

    csv_path = expand_path(args.data) if args.data else choose_file(csv_candidates, "CSV-файл с данными")
    template_path = (
        expand_path(args.template)
        if args.template
        else choose_file(template_candidates, "HTML-шаблон чека")
    )

    fieldnames, rows, csv_encoding = load_csv(csv_path, args.encoding, args.delimiter)
    selected_indexes = choose_rows(rows, fieldnames, args.rows, args.name_column)
    if not selected_indexes:
        raise SystemExit("Не выбрано ни одной строки CSV.")

    template_file = read_text_auto(template_path, args.encoding)
    warn_about_placeholders(template_file.text, fieldnames)

    output_dir = expand_path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "html").mkdir(parents=True, exist_ok=True)

    font_file = find_font_file(args.font_file, [cwd, csv_path.parent, template_path.parent, output_dir])
    if font_file:
        print(f"\nШрифт для PDF: {font_file}")
    else:
        print(
            "\nШрифт Roboto/Liberation Sans не найден автоматически. "
            "PDF будет использовать системные Roboto/Liberation Sans/Arial, если они доступны. "
            "Для строгого подключения передайте --font-file path/to/Roboto-Regular.ttf"
        )
    css_text = pdf_css(font_file)

    html_paths: list[Path] = []
    pdf_paths: list[Path] = []
    for row_index in selected_indexes:
        row_number = row_index + 1
        row = rows[row_index]
        values = values_for_row(row, row_number, csv_path, template_path)
        rendered = render_template(template_file.text, values, args.allow_html)
        rendered = inject_head_items(rendered, template_path.parent, css_text)

        html_path, pdf_path = output_paths(
            output_dir, csv_path, template_path, row, row_number, args.name_column
        )
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(rendered, encoding="utf-8")
        html_paths.append(html_path)

        if not args.html_only:
            convert_html_to_pdf(
                rendered,
                pdf_path,
                template_path.parent,
                show_warnings=args.show_pdf_warnings,
            )
            pdf_paths.append(pdf_path)

    print("\nГотово:")
    print(f"  CSV: {display_path(csv_path)} ({csv_encoding})")
    print(f"  Шаблон: {display_path(template_path)} ({template_file.encoding})")
    print(f"  HTML: {len(html_paths)} файл(ов) в {display_path(output_dir / 'html')}")
    if args.html_only:
        print("  PDF: пропущено из-за --html-only")
        return 0

    print(f"  PDF: {len(pdf_paths)} файл(ов) в {display_path(output_dir)}")
    if args.zip and pdf_paths:
        zip_path = create_pdf_zip(pdf_paths, output_dir)
        print(f"  ZIP: {display_path(zip_path)}")

    open_mode = "none" if args.no_open else args.open_mode
    if open_mode == "folder":
        open_generated(output_dir)
    elif open_mode == "first" and pdf_paths:
        open_generated(pdf_paths[0])
    elif open_mode == "all":
        for pdf_path in pdf_paths:
            open_generated(pdf_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
