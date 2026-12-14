"""CSV/XLSX formula-injection guard (STANDARD.md C.3). Use for every export.

Use `writer(target)` instead of `csv.writer(target)`; for XLSX wrap each cell in safe_cell().
"""

import csv

_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Stop spreadsheets running a text cell as a formula. Only strings are touched."""
    if isinstance(value, str) and value.startswith(_FORMULA_STARTS):
        return "'" + value
    return value


class SafeWriter:
    """A csv.writer that neutralises formulas in every text cell."""

    def __init__(self, target):
        self._writer = csv.writer(target)

    def writerow(self, row):
        return self._writer.writerow([safe_cell(v) for v in row])

    def writerows(self, rows):
        for row in rows:
            self.writerow(row)


def writer(target):
    return SafeWriter(target)
