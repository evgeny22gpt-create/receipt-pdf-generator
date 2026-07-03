# Receipt Generator PDF

Desktop app for batch-generating PDF receipts from CSV data and HTML templates.

![Main window](screenshots/main-window.png)

## What It Does

- Finds CSV files and HTML templates in selected folders.
- Lets you choose exact rows: `all`, `1`, `1-3`, `1,4,7`, or selected rows in the table.
- Replaces placeholders like `{{Клиент}}`, `{Сумма}`, `${Дата}` in an HTML template.
- Creates one HTML and one PDF per selected CSV row.
- Supports Cyrillic text through Roboto/Liberation-style font fallback.
- Keeps long table text inside cells with wrapping and fixed table layout.
- Opens generated PDF files or the output folder.
- Creates a ZIP archive with generated PDF files.
- Provides HTML/PDF preview for the first selected row.
- Includes automated smoke tests.

## Quick Start

Double-click:

```text
run_receipt_generator.bat
```

If the app has been packaged, the launcher opens:

```text
dist\ReceiptGenerator\ReceiptGenerator.exe
```

Otherwise it falls back to:

```text
C:\Python314\pythonw.exe receipt_generator_app.pyw
```

## Example Data

Built-in sample:

- `sample_data/receipts_test_batch.csv`
- `sample_templates/receipt_template.html`

Portfolio example:

- `examples/agency_receipts/agency_receipts.csv`
- `examples/agency_receipts/agency_receipt_template.html`

CLI run:

```bash
python receipt_pdf_generator.py --data examples/agency_receipts/agency_receipts.csv --template examples/agency_receipts/agency_receipt_template.html --rows all --zip --no-open
```

## Build EXE

Install dependencies and build:

```powershell
.\build_exe.ps1
```

The executable will be created at:

```text
dist\ReceiptGenerator\ReceiptGenerator.exe
```

## Tests

```bash
python -m unittest -v test_receipt_generator.py
python receipt_generator_app.py --smoke
```

## Notes For Windows

WeasyPrint needs native GTK/Pango libraries. This machine already has a working runtime in:

```text
C:\Program Files\Tesseract-OCR
```

The app configures that runtime automatically.
