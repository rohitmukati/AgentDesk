---
name: word-documents
description: Create or edit Word (.docx) documents with python-docx - headings, paragraphs, lists, tables, images.
---

# Word documents with python-docx

Use `sandbox_run_python`. Save the document in the current folder (for example `report.docx`).
The sandbox cannot render a .docx to look at it, so you prove it is valid by reopening it and printing its structure.

## Steps
1. Plan the outline first (title, sections, what each section says). Write the real content; no placeholder text.
2. Build with `docx.Document()`: `add_heading(text, level)` for the title (level 0) and sections (1, 2), `add_paragraph`
   for text, `style="List Bullet"` / `"List Number"` for lists, `add_table(rows, cols)` with `style="Light Grid Accent 1"`
   for tables, `add_picture("chart.png", width=Inches(6))` for an image you made earlier (for example with the charts skill).
3. Keep paragraphs short, use headings instead of bold text as titles, one idea per paragraph.
4. To edit an existing document, open it with `Document(path)`, change paragraphs or table cells, and save under a new name
   unless the user asked you to change the original. Replace text inside runs to keep the formatting.
5. After saving, reopen the file and print the headings and the number of paragraphs and tables.
6. Tell the user the file name and give a two-line summary of what is in it.

## Example
```python
from docx import Document
from docx.shared import Inches

doc = Document()
doc.add_heading("Quarterly report", 0)
doc.add_heading("Summary", 1)
doc.add_paragraph("Sales grew 12% compared with the previous quarter.")
doc.add_paragraph("Strong demand in the north region", style="List Bullet")
table = doc.add_table(rows=1, cols=2, style="Light Grid Accent 1")
table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Region", "Sales"
for region, sales in [("North", "120"), ("South", "90")]:
    cells = table.add_row().cells
    cells[0].text, cells[1].text = region, sales
doc.save("report.docx")

check = Document("report.docx")
print([p.text for p in check.paragraphs if p.style.name.startswith("Heading") or p.style.name == "Title"])
print(len(check.paragraphs), "paragraphs,", len(check.tables), "tables")
```

## Rules
- Every run is a new process: import everything again each time.
- Only python-docx and pillow are available for documents (no internet, no pip). No PDF conversion is possible here.
- Do not overwrite a document the user uploaded unless they ask you to.
