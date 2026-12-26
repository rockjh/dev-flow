"""python-api 文件夹具所需的二进制与表格字节构造辅助。"""


from __future__ import annotations

import html
import io
import re
import zipfile
from typing import Any


def _binary_schema(endpoint: dict[str, Any]) -> dict[str, Any] | None:
    body = endpoint.get("request_body", {}) if isinstance(endpoint.get("request_body"), dict) else {}
    pending: list[Any] = [body]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if value.get("format") == "binary":
                return value
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return None


def _fixture_variable(endpoint_id: str, fixture_type: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9]+", "_", endpoint_id).strip("_").upper() or "ENDPOINT"
    return f"{prefix}_FILE_{fixture_type.replace('-', '_').upper()}"


def _xlsx_bytes(columns: list[str], rows: list[list[str]]) -> bytes:
    strings = [*columns, *(cell for row in rows for cell in row)]
    unique = list(dict.fromkeys(strings))
    indexes = {value: index for index, value in enumerate(unique)}
    cells: list[str] = []
    for row_index, row in enumerate([columns, *rows], 1):
        rendered = "".join(
            f'<c r="{chr(65 + column_index)}{row_index}" t="s"><v>{indexes[cell]}</v></c>'
            for column_index, cell in enumerate(row)
        )
        cells.append(f'<row r="{row_index}">{rendered}</row>')
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '</Relationships>'
        ),
        "xl/worksheets/sheet1.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(cells)}</sheetData></worksheet>'
        ),
        "xl/sharedStrings.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" uniqueCount="{len(unique)}">'
            + "".join(f"<si><t>{html.escape(value)}</t></si>" for value in unique)
            + "</sst>"
        ),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content.encode("utf-8"))
    return output.getvalue()


def _fixture_bytes(fixture_type: str, excel: bool, columns: list[str]) -> bytes:
    if fixture_type == "empty":
        return b""
    if not excel:
        return b"invalid\n" if fixture_type in {"invalid-content", "invalid-mime"} else b"valid\n"
    if fixture_type == "header-only":
        return _xlsx_bytes(columns, [])
    if fixture_type == "missing-column":
        return _xlsx_bytes(columns[:-1] or ["missing"], [["1"] * max(1, len(columns) - 1)])
    if fixture_type == "invalid-content":
        return _xlsx_bytes(columns, [["__INVALID__"] * len(columns)])
    return _xlsx_bytes(columns, [[str(index + 1) for index in range(len(columns))]])
