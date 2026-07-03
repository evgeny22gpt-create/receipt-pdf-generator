# Agency Receipts Example

This example shows a realistic small-agency use case:

- `agency_receipts.csv` contains five client payment rows.
- `agency_receipt_template.html` is an HTML receipt template with placeholders.
- Run it from the app or from the CLI:

```bash
python receipt_pdf_generator.py --data examples/agency_receipts/agency_receipts.csv --template examples/agency_receipts/agency_receipt_template.html --rows all --zip --no-open
```
