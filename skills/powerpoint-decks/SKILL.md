---
name: powerpoint-decks
description: Create or edit PowerPoint (.pptx) presentations with python-pptx - title slide, bullet slides, images, simple tables.
---

# PowerPoint decks with python-pptx

Use `sandbox_run_python`. Save the deck in the current folder (for example `deck.pptx`).
The sandbox cannot render slides to images, so you prove the deck is valid by reopening it and printing every slide's title.

## Steps
1. Plan the story first: one message per slide, 5 to 8 slides unless the user says otherwise. Write real content.
2. Use the 16:9 size (`prs.slide_width = Inches(13.333)`, `prs.slide_height = Inches(7.5)`) and the built-in layouts:
   0 = title, 1 = title + content, 5 = title only, 6 = blank.
3. Keep slides light: a title and at most 5 short bullets (under 12 words each). Put detail in the answer, not on the slide.
4. Charts: make the PNG first (use the charts skill), then `slide.shapes.add_picture("chart.png", Inches(1), Inches(1.6), width=Inches(8))`.
5. Tables: `slide.shapes.add_table(rows, cols, left, top, width, height).table`, fill `cell.text`.
6. Speaker notes only when the user asks: `slide.notes_slide.notes_text_frame.text = "..."`.
7. To edit an existing deck use `Presentation(path)` and save under a new name unless the user asked otherwise.
8. After saving, reopen the file and print `[(i, slide.shapes.title.text if slide.shapes.title else "") ...]`.
9. Tell the user the file name and list the slide titles.

## Example
```python
from pptx import Presentation
from pptx.util import Inches

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)

title = prs.slides.add_slide(prs.slide_layouts[0])
title.shapes.title.text = "Quarterly review"
title.placeholders[1].text = "Sales and next steps"

body = prs.slides.add_slide(prs.slide_layouts[1])
body.shapes.title.text = "Highlights"
frame = body.placeholders[1].text_frame
frame.text = "Sales grew 12% quarter on quarter"
for line in ["North region led the growth", "Costs stayed flat"]:
    frame.add_paragraph().text = line

prs.save("deck.pptx")

check = Presentation("deck.pptx")
print([(i + 1, s.shapes.title.text if s.shapes.title else "") for i, s in enumerate(check.slides)])
```

## Rules
- Every run is a new process: import everything again each time.
- Only python-pptx and pillow are available for decks (no internet, no pip). Do not use fonts or images from the web.
- Do not overwrite a deck the user uploaded unless they ask you to.
