"""Excel export of everything the project stores.

``build_workbook`` turns named tables (lists of row dictionaries) into one
``.xlsx`` file with a styled header row per sheet, frozen headers and
readable column widths. It has no Streamlit import so it can be tested.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from dashboard.testing import data_dir

EXCEL_NAME = "ai_adapter_results.xlsx"
HEADER_COLORS = ("7C3AED", "2563EB", "0D9488", "DB2777", "EA580C", "16A34A", "D97706")
_MAX_WIDTH = 60


def _cell(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return str(value)


def build_workbook(
    sheets: Mapping[str, Sequence[Mapping[str, object]]],
    *,
    notes: Sequence[tuple[str, str]] = (),
) -> bytes:
    """Return ``.xlsx`` bytes with one sheet per table, plus an About sheet."""

    workbook = Workbook()
    about = workbook.active
    about.title = "About"
    about.append(["FailSafe AI Gateway: stored data export"])
    about["A1"].font = Font(bold=True, size=14, color="7C3AED")
    about.append([])
    about.append(["Sheet", "What it contains", "Rows"])
    for column in "ABC":
        about[f"{column}3"].font = Font(bold=True, color="FFFFFF")
        about[f"{column}3"].fill = PatternFill("solid", fgColor="312E81")
    descriptions = dict(notes)
    for name, rows in sheets.items():
        about.append([name, descriptions.get(name, ""), len(rows)])
    about.column_dimensions["A"].width = 22
    about.column_dimensions["B"].width = 90
    about.column_dimensions["C"].width = 10

    for index, (name, rows) in enumerate(sheets.items()):
        sheet = workbook.create_sheet(title=name[:31])
        columns: list[str] = []
        for row in rows:
            for key in row:
                if key not in columns:
                    columns.append(key)
        if not columns:
            sheet.append(["No data recorded yet."])
            continue
        sheet.append(columns)
        color = HEADER_COLORS[index % len(HEADER_COLORS)]
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=color)
            cell.alignment = Alignment(vertical="center")
        for row in rows:
            sheet.append([_cell(row.get(column)) for column in columns])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for position, column in enumerate(columns, start=1):
            longest = max(
                [len(str(column))]
                + [len(str(_cell(row.get(column)) or "")) for row in rows[:500]]
            )
            sheet.column_dimensions[get_column_letter(position)].width = min(
                _MAX_WIDTH, max(10, longest + 2)
            )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def excel_file() -> Path:
    return data_dir() / EXCEL_NAME


def save_workbook(data: bytes, path: Path | None = None) -> Path:
    path = path or excel_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path
