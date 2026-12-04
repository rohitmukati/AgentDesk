---
name: charts
description: Draw charts and plots (line, bar, scatter, pie, histogram) from data as PNG files with matplotlib in the sandbox.
---

# Charts with matplotlib

Use `sandbox_run_python`. The sandbox has no display, so select the file-only backend before importing pyplot.

## Steps
1. Load the data (user files are in `uploads/`, files you made earlier are in the current folder). Print `df.head()` and
   `df.dtypes` first if you have not seen the data yet; never guess column names.
2. Draw ONE chart per figure. Pick the type from the question: trend over time -> line, comparison of categories -> bar,
   relation of two numbers -> scatter, share of a whole (few parts only) -> pie, distribution -> histogram.
3. Always add a title, axis labels (with units), and a legend when there is more than one series. Use `figsize=(8, 5)`,
   `tight_layout()` and `dpi=150`.
4. Save as PNG with a clear name (for example `sales_by_month.png`), call `plt.close()`, and print the saved file name.
5. Look at the result with `workspace_show_file` before you answer. If labels overlap or the chart is empty, fix it and run again.
6. Tell the user the file name and what the chart shows (one or two sentences, with the real numbers you saw).

## Example
```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

df = pd.DataFrame({"Month": ["Jan", "Feb", "Mar"], "Sales": [120, 150, 90]})
fig, ax = plt.subplots(figsize=(8, 5))
ax.bar(df["Month"], df["Sales"], color="#4c78a8")
ax.set_title("Sales by month")
ax.set_xlabel("Month")
ax.set_ylabel("Sales (units)")
ax.grid(axis="y", alpha=0.3)
fig.tight_layout()
fig.savefig("sales_by_month.png", dpi=150)
plt.close(fig)
print("saved sales_by_month.png")
```

## Rules
- Every run is a new process: import everything again each time.
- Only matplotlib, pandas and numpy are installed (no seaborn or plotly, no internet, no pip).
- Do not overwrite the user's data file; write charts to a new `.png`.
