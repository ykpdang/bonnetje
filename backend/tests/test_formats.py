from dataclasses import replace

import pytest
from ah_fixtures import receipt_pair

from bonnetje.ah.formats import parse_receipt, parsed_with
from bonnetje.ah.formats import receipt_gql_1 as fmt
from bonnetje.ah.parse import AHFormatError, check_ranges


def test_missing_required_field_names_path() -> None:
    item, detail = receipt_pair("R0003")
    del detail["products"][0]["amount"]
    with pytest.raises(AHFormatError) as info:
        fmt.parse(item, detail)
    assert info.value.field_path == "products.0.amount"
    assert info.value.format_id == "receipt.gql.1"


def test_missing_list_date_names_path() -> None:
    item, detail = receipt_pair("R0003")
    del item["dateTime"]
    with pytest.raises(AHFormatError) as info:
        fmt.parse(item, detail)
    assert info.value.field_path == "dateTime"


def test_wrong_type_rejected() -> None:
    item, detail = receipt_pair("R0003")
    detail["products"][0]["id"] = "abc"
    with pytest.raises(AHFormatError) as info:
        fmt.parse(item, detail)
    assert info.value.field_path == "products.0.id"


def test_list_and_detail_ids_must_match() -> None:
    item, _detail = receipt_pair("R0003")
    _other_item, other_detail = receipt_pair("R0002")
    with pytest.raises(AHFormatError) as info:
        fmt.parse(item, other_detail)
    assert info.value.field_path == "id"


def test_extra_fields_ignored() -> None:
    item, detail = receipt_pair("R0003")
    item["newField"] = {"x": 1}
    detail["newField"] = 1
    detail["products"][0]["newField"] = [1, 2]
    detail["products"][0]["amount"]["currency"] = "EUR"
    detail["discounts"][0]["newField"] = None
    receipt, warnings = fmt.parse(item, detail)
    assert receipt.lines[0].amount_cents == 170
    assert warnings == []


def test_optional_field_missing_warns() -> None:
    item, detail = receipt_pair("R0003")
    for line in detail["products"]:
        del line["indicators"]
    receipt, warnings = fmt.parse(item, detail)
    assert all(line.discount_flag is None for line in receipt.lines)
    assert len(warnings) == len(detail["products"])
    assert all("indicators" in warning for warning in warnings)
    assert "indicators missing on line 3" in warnings

    item, detail = receipt_pair("R0003")
    del detail["address"]
    receipt, warnings = fmt.parse(item, detail)
    assert receipt.store is None
    assert len(warnings) == 1
    assert "address" in warnings[0]


def test_optional_field_wrong_type_warns() -> None:
    item, detail = receipt_pair("R0003")
    detail["products"][1]["weight"] = "heavy"
    receipt, warnings = fmt.parse(item, detail)
    assert receipt.lines[1].weight_amount is None
    assert receipt.lines[1].weight_unit is None
    assert len(warnings) == 1
    assert "weight" in warnings[0]


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("deposit", {"amount": "lots"}, lambda r: r.lines[0].deposit_cents == 0),
        ("price", [], lambda r: r.lines[0].unit_price_cents is None),
        ("indicators", "B", lambda r: r.lines[0].discount_flag is None),
    ],
)
def test_optional_line_fields_unusable_warn(field: str, value: object, check: object) -> None:
    item, detail = receipt_pair("R0003")
    detail["products"][0][field] = value
    receipt, warnings = fmt.parse(item, detail)
    assert callable(check) and check(receipt)
    assert warnings == [f"{field} unusable on line 1"]


def test_discount_type_and_name_missing_warn() -> None:
    item, detail = receipt_pair("R0003")
    del detail["discounts"][0]["type"]
    detail["discounts"][1]["name"] = 5
    receipt, warnings = fmt.parse(item, detail)
    assert receipt.discounts[0].type == ""
    assert receipt.discounts[1].name == ""
    assert len(warnings) == 2


def test_stamps_missing_warns() -> None:
    item, detail = receipt_pair("R0003")
    del detail["stamps"]
    receipt, warnings = fmt.parse(item, detail)
    assert receipt.stamps_cents == 0
    assert warnings == ["stamps missing"]


def test_registry_dispatch() -> None:
    item, detail = receipt_pair("R0003")
    receipt, _warnings = parse_receipt("receipt.gql.1", item, detail)
    assert receipt.ah_receipt_id == "R0003"
    with pytest.raises(KeyError):
        parse_receipt("receipt.gql.999", item, detail)


def test_parsed_with() -> None:
    assert parsed_with("receipt.gql.1") == "receipt.gql.1@1"


def test_check_ranges() -> None:
    receipt, _warnings = fmt.parse(*receipt_pair("R0003"))
    check_ranges(receipt)

    big_line = replace(receipt.lines[0], amount_cents=100000)
    with pytest.raises(AHFormatError):
        check_ranges(replace(receipt, lines=[big_line, *receipt.lines[1:]]))

    big_return = replace(receipt.lines[0], amount_cents=-100000)
    with pytest.raises(AHFormatError):
        check_ranges(replace(receipt, lines=[big_return]))

    check_ranges(replace(receipt, lines=[replace(receipt.lines[0], amount_cents=99999)]))

    many = replace(receipt.lines[0], quantity=1000.0)
    with pytest.raises(AHFormatError):
        check_ranges(replace(receipt, lines=[many]))

    with pytest.raises(AHFormatError):
        check_ranges(replace(receipt, total_cents=500000))
