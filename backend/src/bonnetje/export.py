"""CSV export of receipt lines.

The excluded column is "yes" for a line on a receipt excluded from statistics, else "no".
"""

import csv
import io
from decimal import Decimal
from uuid import UUID

from bonnetje.api import schemas
from bonnetje.periods import AMSTERDAM

COLUMNS = [
    "date",
    "receipt_id",
    "member",
    "receipt_text",
    "product",
    "category_path",
    "group",
    "quantity",
    "weight",
    "unit_price",
    "amount",
    "discount_share",
    "net_amount",
    "excluded",
]

# A spreadsheet reads a cell that starts with one of these as a formula.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _text(value: str) -> str:
    """Make a text cell safe to open in a spreadsheet.

    :param value: The cell text.
    :return: The text, with a leading apostrophe when a spreadsheet would read it as a
        formula.
    """
    return f"'{value}" if value.startswith(_FORMULA_STARTS) else value


def _euros(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(cents), 100)
    return f"{sign}{whole}.{rest:02d}"


def _number(value: float) -> str:
    return format(Decimal(str(value)).normalize(), "f")


def _row(line: schemas.Line, members: dict[UUID, str] | None) -> list[str]:
    group = "Unknown" if line.group.kind == "unknown" else line.group.name
    if line.group.rest:
        group += " (rest)"
    return [
        line.purchased_at.astimezone(AMSTERDAM).date().isoformat(),
        str(line.receipt_id),
        _text(members.get(line.user_id, "")) if members is not None else "",
        _text(line.name),
        _text(line.title or ""),
        _text(" > ".join(node.name for node in line.category_path)),
        _text(group),
        _number(line.quantity),
        _number(line.weight_amount) if line.weight_amount is not None else "",
        _euros(line.shelf_price_cents) if line.shelf_price_cents is not None else "",
        _euros(line.amount_cents),
        _euros(line.discount_share_cents),
        _euros(line.net_cents),
        "yes" if line.excluded else "no",
    ]


def lines_to_csv(
    lines: list[schemas.Line], members: dict[UUID, str] | None, *, header: bool = True
) -> str:
    """Write receipt lines as CSV text.

    :param lines: The lines, in the order to write them.
    :param members: Display names by user id for a household scope; None leaves the
        member column empty.
    :param header: Start with the header row; False lets pieces of one file be joined.
    :return: The header row when asked for, and one row per line.
    """
    out = io.StringIO()
    writer = csv.writer(out)
    if header:
        writer.writerow(COLUMNS)
    for line in lines:
        writer.writerow(_row(line, members))
    return out.getvalue()
