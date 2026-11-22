"""Spreading receipt-level discounts over receipt lines."""

from collections.abc import Sequence

from bonnetje.ah.parse import ParsedDiscount, ParsedLine

_FLAG_FOR_TYPE = {"BONUS": "B", "BBOX": "BB"}


def _split(amount: int, weights: Sequence[int]) -> list[int]:
    """Split an amount in proportion to weights, so the parts sum exactly to the amount.

    Uses largest-remainder rounding. Ties go to the earlier position.

    :param amount: The amount to split, in cents. May be negative.
    :param weights: Non-negative weights with a positive sum.
    :return: One part per weight, summing to amount.
    """
    magnitude = abs(amount)
    total = sum(weights)
    parts = [magnitude * w // total for w in weights]
    remainders = [magnitude * w % total for w in weights]
    leftover = magnitude - sum(parts)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        parts[i] += 1
    sign = -1 if amount < 0 else 1
    return [sign * p for p in parts]


def allocate_discounts(
    lines: Sequence[ParsedLine], discounts: Sequence[ParsedDiscount]
) -> list[int]:
    """Spread receipt discounts over lines, so category totals add up to what was paid.

    A BONUS discount goes to lines flagged B, a BBOX discount to lines flagged BB, any other
    discount to all lines. If no line has the flag, all lines are used. Within the targets, a
    discount is split in proportion to the line amounts (negative amounts count as 0; if all
    are 0, evenly).

    :param lines: The receipt's lines.
    :param discounts: The receipt's discounts.
    :return: One share per line, in line order. Shares sum to the sum of the discount amounts,
        unless there are no lines.
    """
    shares = [0] * len(lines)
    if not lines:
        return shares
    for d in discounts:
        flag = _FLAG_FOR_TYPE.get(d.type)
        targets = [i for i, line in enumerate(lines) if flag and line.discount_flag == flag]
        if not targets:
            targets = list(range(len(lines)))
        weights = [max(lines[i].amount_cents, 0) for i in targets]
        if sum(weights) == 0:
            weights = [1] * len(targets)
        for i, part in zip(targets, _split(d.amount_cents, weights), strict=True):
            shares[i] += part
    return shares
