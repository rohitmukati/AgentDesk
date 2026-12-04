---
name: excel-workbooks
description: Create or edit Excel (.xlsx) workbooks with openpyxl - tables, formulas, number formats, column widths.
---

# Excel workbooks with openpyxl

Use `sandbox_run_python`. Save the workbook in the current folder (for example `report.xlsx`); the user downloads it from
the files panel.

## Steps
1. If the user gave data (CSV/Excel in `uploads/`), load it with pandas and print the columns and a few rows first.
2. Build the workbook with openpyxl: one sheet per topic, header row first, one table per sheet.
3. Make it readable: bold header row with a fill colour, `ws.freeze_panes = "A2"`, column widths set by hand, number
   formats (`"#,##0.00"`, `"0.0%"`, `"yyyy-mm-dd"`), no merged cells inside the data area.
4. Formulas: write them as strings (`ws["D2"] = "=B2*C2"`). openpyxl does NOT calculate them and the sandbox cannot, so a
   viewer that does not recalculate shows empty cells. Use formulas where the user wants a live sheet, and compute the same
   numbers in Python so you can tell the user the results in your answer.
5. To edit an existing workbook use `load_workbook(path)` (never `data_only=True` if you will save it again: that replaces
   formulas by their old values). Save under a new name unless the user asked you to change the original.
6. After saving, reopen the file with `load_workbook` and print the sheet names, dimensions and a few cells to prove it is valid.
7. Tell the user the file name and what each sheet contains.

## Example
```python
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

wb = Workbook()
ws = wb.active
ws.title = "Sales"
ws.append(["Item", "Qty", "Price", "Total"])
for item, qty, price in [("Pen", 10, 1.5), ("Book", 3, 12.0)]:
    ws.append([item, qty, price, None])
for row in range(2, ws.max_row + 1):
    ws[f"D{row}"] = f"=B{row}*C{row}"
    ws[f"C{row}"].number_format = "#,##0.00"
    ws[f"D{row}"].number_format = "#,##0.00"
for cell in ws[1]:
    cell.font = Font(bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor="4C78A8")
for column, width in zip("ABCD", (14, 8, 10, 12)):
    ws.column_dimensions[column].width = width
ws.freeze_panes = "A2"
wb.save("report.xlsx")

check = load_workbook("report.xlsx")
print(check.sheetnames, check["Sales"].dimensions, check["Sales"]["D2"].value)
```

## Rules
- Every run is a new process: import everything again each time.
- Only openpyxl, pandas and numpy are available (no xlsxwriter, no internet).
- Do not overwrite the user's data file unless they ask you to.
