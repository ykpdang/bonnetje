"""Product format product.gql.1: the GraphQL product(id) shape of 2026-11-21.

Core fields must be present with the right type, or parse raises AHFormatError. Optional
fields may be missing or unusable: they then become None (or an empty path) and parse adds a
warning. A null optional field is a normal value and gives no warning.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, ValidationError

from bonnetje.ah.parse import AHFormatError, ParsedProduct

FORMAT_ID = "product.gql.1"
PARSER_REV = 1

FIELDS = "id hqId title brand category salesUnitSize taxonomies { id name }"


class Model(BaseModel):
    """The product object. The category path comes from taxonomies and category."""

    model_config = ConfigDict(extra="ignore")

    id: StrictInt
    hqId: StrictInt
    title: StrictStr
    brand: Any | None = None
    category: Any | None = None
    salesUnitSize: Any | None = None
    taxonomies: Any | None = None


def taxonomy_path(nodes: list[dict[str, Any]], category: str | None) -> list[tuple[int, str]]:
    """Return the category path of a product from AH's taxonomy nodes.

    AH may list a second path after the first. A second path starts at the first node after
    index 0 whose name equals the first segment of category (the text before the first "/").

    :param nodes: The taxonomies in AH's order, each with an id and a name.
    :param category: AH's category text, for example "Kaas/Geraspte kaas", or None.
    :return: The (id, name) pairs of the first path, top first.
    """
    path = [(node["id"], node["name"]) for node in nodes]
    if category:
        first = category.split("/", 1)[0]
        for index in range(1, len(path)):
            if path[index][1] == first:
                return path[:index]
    return path


def _optional_text(model: Model, field: str, warnings: list[str]) -> str | None:
    if field not in model.model_fields_set:
        warnings.append(f"{field} missing")
        return None
    value = getattr(model, field)
    if value is None:
        return None
    if not isinstance(value, str):
        warnings.append(f"{field} unusable")
        return None
    return value


def _is_node(node: Any) -> bool:
    return (
        isinstance(node, dict)
        and isinstance(node.get("id"), int)
        and not isinstance(node.get("id"), bool)
        and isinstance(node.get("name"), str)
    )


def _path(model: Model, category: str | None, warnings: list[str]) -> list[tuple[int, str]]:
    if "taxonomies" not in model.model_fields_set:
        warnings.append("taxonomies missing")
        return []
    nodes = model.taxonomies
    if nodes is None:
        return []
    if not isinstance(nodes, list) or not all(_is_node(node) for node in nodes):
        warnings.append("taxonomies unusable")
        return []
    return taxonomy_path(nodes, category)


def parse(raw: dict[str, Any]) -> tuple[ParsedProduct, list[str]]:
    """Translate one product into the app's structure.

    :param raw: The product object from the GraphQL response.
    :return: The product and warnings about optional fields, such as "brand missing".
    :raises AHFormatError: If a core field is missing or has the wrong type. The field path is
        dotted, for example "title".
    """
    try:
        model = Model.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        path = ".".join(str(part) for part in first["loc"])
        raise AHFormatError(FORMAT_ID, path, first["msg"]) from None
    warnings: list[str] = []
    brand = _optional_text(model, "brand", warnings)
    category = _optional_text(model, "category", warnings)
    size = _optional_text(model, "salesUnitSize", warnings)
    return (
        ParsedProduct(
            webshop_id=model.id,
            hq_id=model.hqId,
            title=model.title,
            brand=brand,
            sales_unit_size=size,
            path=_path(model, category, warnings),
        ),
        warnings,
    )
