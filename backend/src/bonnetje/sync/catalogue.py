"""The catalogue crawl: AH's whole range, read category by category into catalogue_product.

A crawl starts at most once every catalogue_interval_days. It lists the top-level categories
(see bonnetje.ah.catalogue) and reads each one page by page. The work is done in slices of at
most a budget of requests: the worker runs one slice a day, after the daily syncs, and its
budget normally holds a whole crawl; a crawl it cannot finish goes on the next day. Each page
is stored together with the crawl's progress in one transaction, so a slice can stop anywhere
and the next one goes on from there. Results can shift between pages while a
crawl runs, so a crawl can miss a product AH still sells. When the last category is done,
products that neither this crawl nor the previous finished one found are marked gone; a
product found again is no longer gone.

A category whose first page reaches AH's result cap is crawled through its child categories,
as AH lists them plus those already stored. When AH does not list them, or neither AH nor the
stored taxonomy knows any, the category itself is also read page by page up to the cap.

A category with more than REACH products, or one at the cap that is read by itself, is split
when paging cannot reach all of it: while it is paged, the crawl keeps the ids of the products
found and a score per brand (each product adds its position, so brands with many and late
products score highest). When AH refuses a page of it, or the pages end at the cap, the
category is read once more per brand, highest score first, as a search for the brand's name
within the category, and only as far as paging reached. A search that matches more products
than that is split further by the words of the titles it found: the search text and one word,
for at most SPLIT_WORDS words, the most frequent first, leaving out words that every title
had. The category is done when the products found reach its total; AH's total of a category
at the cap is not its real size, so such a category is read through all its searches. When
the searches run out first, the category is recorded as failed and its stored child
categories take its place, as for a failed page.

A slice uses the instance's anonymous AH session (see bonnetje.sync.anonymous), never the
login of a user, and holds the crawl's lock while it runs, so two slices never run at once.
When AH answers a page with a GraphQL error, the page is asked again as SPLIT smaller pages,
unless the category is being split, which then starts its searches instead. A
page that still fails is recorded on the crawl with its error, the category's child categories
take its place in the crawl, and the crawl goes on. When the crawl finishes, products of a
failed category and of the categories below it are not marked gone. When AH rejects the
token, the client renews it once and asks again. Any other AH error stops the slice and is
recorded; a token AH rejects even after the renewal also makes the next slice renew it before
its first request, and a failed renewal is not counted against the page.
An error that stops a slice, even before its first page, is recorded on the crawl, so the
worker tries again the next day only. A page that stops the crawl on MAX_STALLS slices in a
row is given up like a failed page; a search that does so is skipped.
Only data that is the same for every member is stored.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.ah import catalogue as ah_catalogue
from bonnetje.ah.catalogue import (
    TOP_CATEGORIES,
    CatalogueItem,
    CataloguePage,
    catalogue_query,
    children_query,
    parse_children,
    parse_page,
    search_query,
    title_words,
)
from bonnetje.ah.client import AHAuthError, AHClient, AHError, AHGraphQLError
from bonnetje.ah.parse import AHFormatError
from bonnetje.config import Settings
from bonnetje.db.engine import system_session
from bonnetje.db.models import CatalogueCrawl, CatalogueProduct, Taxonomy
from bonnetje.sync.anonymous import SessionFailed, anonymous_client, forget_access_token
from bonnetje.sync.lock import LockBusy, named_lock
from bonnetje.sync.products import insert_taxonomy_nodes
from bonnetje.sync.receipts import error_message

log = logging.getLogger("bonnetje.catalogue")

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
MAX_STALLS = 3
BEYOND_CAP = "beyond AH's result cap"
CRAWL_LOCK = "catalogue-crawl"
SPLIT_WORDS = 30

# An entry of a crawl's todo: a category id, or the state of a category being split.
Entry = int | dict[str, Any]


@dataclass(frozen=True)
class SliceResult:
    """What one slice did.

    requests is the number of requests sent to AH and products the number of products
    stored. started and finished tell whether the slice started a crawl or finished one; gone
    is the number of products the finished crawl marked gone (missed by it and by the
    previous finished crawl). error is why the slice stopped early. skipped is why nothing
    ran: "not_due" (no crawl is open and the last one is younger than the interval) or
    "busy" (another slice is running). failed describes the pages
    this slice could not read, one text each.
    """

    requests: int = 0
    products: int = 0
    started: bool = False
    finished: bool = False
    gone: int = 0
    error: str | None = None
    skipped: str | None = None
    failed: tuple[str, ...] = ()


class CrawlAuthError(AHAuthError):
    """AH rejected the token during a slice; result is what the slice did until then."""

    def __init__(self, message: str, result: SliceResult) -> None:
        super().__init__(message)
        self.result = result


async def store_page(session: AsyncSession, items: list[CatalogueItem], now: datetime) -> int:
    """Insert or update the products of a search page and their category nodes.

    A product found again is no longer gone. A product without a category path or an image
    keeps the stored one.

    :param session: Any session; the catalogue and taxonomy tables are shared.
    :param items: The products of the page.
    :param now: Stored as last_seen_at.
    :return: How many products were stored.
    """
    unique = {item.webshop_id: item for item in items}
    if not unique:
        return 0
    await insert_taxonomy_nodes(session, [item.path for item in unique.values()])
    rows = [
        {
            "webshop_id": item.webshop_id,
            "hq_id": item.hq_id,
            "title": item.title,
            "brand": item.brand,
            "sales_unit_size": item.sales_unit_size,
            "shelf_cents": item.shelf_cents,
            "unit_price_cents": item.unit_price_cents,
            "unit_price_unit": item.unit_price_unit,
            "nutri_score": item.nutri_score,
            "taxonomy_id": item.path[-1][0] if item.path else None,
            "image_url": item.image_url,
            "orderable": item.orderable,
            "availability_label": item.availability_label,
            "last_seen_at": now,
            "gone_at": None,
        }
        for item in unique.values()
    ]
    statement = insert(CatalogueProduct).values(rows)
    excluded = statement.excluded
    kept = {"taxonomy_id", "image_url"}
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[CatalogueProduct.webshop_id],
            set_={name: getattr(excluded, name) for name in rows[0] if name not in kept}
            | {
                name: func.coalesce(getattr(excluded, name), getattr(CatalogueProduct, name))
                for name in kept
            },
        )
    )
    return len(rows)


async def _top_categories(session: AsyncSession) -> list[int]:
    """Return TOP_CATEGORIES, then the other top levels of the stored taxonomy by id."""
    stored = await session.scalars(
        select(Taxonomy.id).where(Taxonomy.parent_id.is_(None)).order_by(Taxonomy.id)
    )
    seeds = list(TOP_CATEGORIES)
    return seeds + [node for node in stored if node not in seeds]


async def _children(session: AsyncSession, taxonomy_id: int) -> list[int]:
    rows = await session.scalars(
        select(Taxonomy.id).where(Taxonomy.parent_id == taxonomy_id).order_by(Taxonomy.id)
    )
    return list(rows)


async def _with_descendants(session: AsyncSession, roots: list[int]) -> set[int]:
    """Return the given categories and every category below them."""
    seen = set(roots)
    level = list(seen)
    while level:
        rows = await session.scalars(select(Taxonomy.id).where(Taxonomy.parent_id.in_(level)))
        level = [node for node in rows if node not in seen]
        seen.update(level)
    return seen


def _category(entry: Entry) -> int:
    return entry if isinstance(entry, int) else entry["category"]


def _categories(todo: list[Entry]) -> set[int]:
    return {_category(entry) for entry in todo}


def _new_split(taxonomy_id: int, total: int) -> dict[str, Any]:
    """Return the state of a category that is paged while keeping what a split needs.

    seen holds the ids of the products found and brands the score of each brand.
    """
    return {"category": taxonomy_id, "total": total, "seen": [], "brands": {}}


def _seen(split: dict[str, Any], found: CataloguePage) -> dict[str, Any]:
    """Return a copy of a split with the products AH listed on a page added to its seen ids.

    Products the page leaves out of its items count too, as AH's total counts them.
    """
    return {**split, "seen": sorted(set(split["seen"]) | found.listed_ids)}


def _scored(split: dict[str, Any], found: CataloguePage, offset: int) -> dict[str, Any]:
    """Return a copy of a split with a page's products added to its seen ids and brand scores.

    :param offset: The position of the page's first product in the category.
    """
    brands = dict(split["brands"])
    for index, item in enumerate(found.items):
        if item.brand:
            brands[item.brand] = brands.get(item.brand, 0) + offset + index + 1
    return {**_seen(split, found), "brands": brands}


def _searching(split: dict[str, Any], reach: int, page: int, error: str) -> dict[str, Any]:
    """Return a split that goes on with a search per brand, highest score first.

    reach is how many products paging can reach, page the first page it could not read and
    error why. queries lists the searches, at is the one in progress, and words counts the
    words in the titles it found, with counted the number of titles counted.
    """
    brands = split["brands"]
    queries = sorted(brands, key=lambda brand: (-brands[brand], brand))
    rest = {key: value for key, value in split.items() if key != "brands"}
    return {
        **rest,
        "reach": reach,
        "page": page,
        "error": error,
        "queries": queries,
        "at": 0,
        "words": {},
        "counted": 0,
    }


def _complete(split: dict[str, Any]) -> bool:
    """Tell whether a split found all products of its category.

    AH's total of a category at the cap is not its real size, so such a split never is.
    """
    return split["total"] < ah_catalogue.RESULT_CAP and len(split["seen"]) >= split["total"]


def _narrower(search: str, words: dict[str, int], counted: int, queued: list[str]) -> list[str]:
    """Return the searches that split a search matching more products than paging reaches.

    :param search: The search.
    :param words: How many of the titles it found have each word.
    :param counted: How many titles were counted.
    :param queued: The searches already queued, which are left out.
    :return: The search text with one more word, for at most SPLIT_WORDS words, the most
        frequent first; words of the search and words every title had are left out.
    """
    known = set(search.lower().split())
    usable = [word for word in words if word not in known and words[word] < counted]
    usable.sort(key=lambda word: (-words[word], word))
    narrower = [f"{search} {word}" for word in usable[:SPLIT_WORDS]]
    return [query for query in narrower if query not in queued]


def _failed_split(split: dict[str, Any]) -> dict[str, Any]:
    """Return the failed page a split records when its searches run out."""
    found = f"{len(split['seen'])} of {split['total']} products found"
    return {
        "category": split["category"],
        "page": split["page"],
        "error": f"{found}; {split['error']}",
    }


async def _open_crawl(session: AsyncSession) -> CatalogueCrawl | None:
    return (
        await session.execute(
            select(CatalogueCrawl).where(CatalogueCrawl.finished_at.is_(None)).with_for_update()
        )
    ).scalar_one_or_none()


async def _last_started(session: AsyncSession) -> datetime | None:
    return await session.scalar(select(func.max(CatalogueCrawl.started_at)))


async def _start(now: datetime, interval: timedelta, new: bool) -> tuple[int | None, bool]:
    """Return the open crawl, starting one when none is open and one is due or new is set.

    A crawl is due when the last one started at least interval ago.

    :return: The crawl's id, or None when none is open or due, and whether it was started.
    """
    async with system_session() as session:
        crawl = await _open_crawl(session)
        if crawl is not None:
            return crawl.id, False
        last = await _last_started(session)
        if not new and last is not None and last > now - interval:
            return None, False
        crawl = CatalogueCrawl(started_at=now, todo=await _top_categories(session), next_page=0)
        session.add(crawl)
        await session.flush()
        log.info("catalogue crawl %s started with %d categories", crawl.id, len(crawl.todo))
        return crawl.id, True


async def _finish(session: AsyncSession, crawl: CatalogueCrawl, now: datetime) -> int:
    """Close a crawl and mark gone the products that it and the previous finished crawl missed.

    Crawls never overlap, so a product last seen before the previous finished crawl started
    was found by neither. Without a previous finished crawl nothing is marked gone. Products
    of the categories this crawl or the previous one failed to read, and products without a
    category, are never marked gone by a crawl with failures.

    :return: How many products were marked gone.
    """
    last = (
        await session.execute(
            select(CatalogueCrawl.started_at, CatalogueCrawl.failed)
            .where(CatalogueCrawl.finished_at.is_not(None), CatalogueCrawl.id != crawl.id)
            .order_by(CatalogueCrawl.started_at.desc())
            .limit(1)
        )
    ).one_or_none()
    previous = last.started_at if last is not None else None
    count = 0
    if previous is not None:
        statement = update(CatalogueProduct).where(
            CatalogueProduct.last_seen_at < previous, CatalogueProduct.gone_at.is_(None)
        )
        # A category the previous crawl failed to read says nothing about its products.
        failures = [*crawl.failed, *(last.failed if last is not None else [])]
        if failures:
            unread = await _with_descendants(session, [item["category"] for item in failures])
            statement = statement.where(
                CatalogueProduct.taxonomy_id.is_not(None),
                CatalogueProduct.taxonomy_id.not_in(unread),
            )
        gone = await session.execute(
            statement.values(gone_at=now).returning(CatalogueProduct.webshop_id)
        )
        count = len(gone.all())
    crawl.finished_at = now
    log.info(
        "catalogue crawl %s finished after %d requests; %d products gone",
        crawl.id,
        crawl.requests,
        count,
    )
    return count


async def _record_error(
    crawl_id: int, now: datetime, message: str, *, stalled: bool = True
) -> None:
    """Record that a slice stopped on an error.

    :param stalled: Count the stop against the page the crawl is at; an error that says
        nothing about the page (the session's token) is not counted.
    """
    async with system_session() as session:
        await session.execute(
            update(CatalogueCrawl)
            .where(CatalogueCrawl.id == crawl_id)
            .values(
                last_run_at=now,
                last_error=message,
                stalls=CatalogueCrawl.stalls + (1 if stalled else 0),
            )
        )


async def _fail_split(
    session: AsyncSession, todo: list[Entry], split: dict[str, Any]
) -> tuple[list[Entry], dict[str, Any]]:
    """End a split whose searches ran out: its stored child categories take its place.

    :return: The crawl's new todo and the failed page to record.
    """
    failed = _failed_split(split)
    log.warning(
        "catalogue crawl could not read all of category %s: %s", split["category"], failed["error"]
    )
    children = await _children(session, split["category"])
    queued = _categories(todo)
    return [child for child in children if child not in queued] + todo[1:], failed


async def _end_paging(
    session: AsyncSession,
    todo: list[Entry],
    split: dict[str, Any],
    reach: int,
    page: int,
    error: str,
) -> tuple[list[Entry], dict[str, Any] | None]:
    """Go on with a split's searches once paging can read no further.

    :param todo: The crawl's todo, the split's category first.
    :param split: The split as paging left it.
    :param reach: How many products paging reached.
    :param page: The first page paging could not read.
    :param error: Why paging could read no further.
    :return: The crawl's new todo and the failed page to record, if the split has no searches
        and did not find all products.
    """
    split = _searching(split, reach, page, error)
    if _complete(split):
        return todo[1:], None
    if split["queries"]:
        log.warning(
            "catalogue crawl reads category %s by %d searches: %s",
            split["category"],
            len(split["queries"]),
            error,
        )
        return [split, *todo[1:]], None
    return await _fail_split(session, todo, split)


async def _store(
    crawl_id: int,
    taxonomy_id: int,
    page: int,
    found: CataloguePage,
    now: datetime,
    *,
    requests: int = 1,
    failure: str | None = None,
    ah_children: list[int] | None = None,
) -> tuple[int, int | None, str | None]:
    """Store one answered page and move the crawl on, finishing it after its last page.

    :param found: The products of the page, as far as they could be read.
    :param requests: How many requests it took to read the page.
    :param failure: Why part of the page could not be read, if so. A category being split
        then goes on with its searches; any other is recorded as failed and its children take
        its place, whatever the page held.
    :param ah_children: The category's child categories as AH lists them, asked for when the
        first page reaches the result cap; None when AH did not list them.
    :return: How many products were stored, how many were marked gone when the crawl
        finished (None while it goes on), and the error of the failed page recorded, if any.
    """
    async with system_session() as session:
        crawl = await session.get(CatalogueCrawl, crawl_id, with_for_update=True)
        if crawl is None:
            return 0, None, None
        stored = await store_page(session, found.items, now)
        todo: list[Entry] = list(crawl.todo)
        failed: dict[str, Any] | None = None
        if todo and _category(todo[0]) == taxonomy_id and crawl.next_page == page:
            entry = todo[0]
            split = entry if isinstance(entry, dict) else None
            reported = min(found.total, ah_catalogue.RESULT_CAP)
            capped = page == 0 and found.total >= ah_catalogue.RESULT_CAP
            if split is None and page == 0 and failure is None:
                if capped or found.total > ah_catalogue.REACH:
                    split = _new_split(taxonomy_id, found.total)
            if split is not None:
                split = _scored(split, found, page * ah_catalogue.PAGE_SIZE)
            children = (
                await _children(session, taxonomy_id) if failure is not None or capped else []
            )
            if capped:
                known = ah_children or []
                children = [*known, *(c for c in children if c not in known)]
            if failure is not None and split is not None:
                log.warning(
                    "catalogue crawl could not read category %s page %s: %s",
                    taxonomy_id,
                    page,
                    failure,
                )
                reach = page * ah_catalogue.PAGE_SIZE
                todo, failed = await _end_paging(session, todo, split, reach, page, failure)
                crawl.next_page = 0
            elif failure is not None:
                log.warning(
                    "catalogue crawl could not read category %s page %s: %s",
                    taxonomy_id,
                    page,
                    failure,
                )
                failed = {"category": taxonomy_id, "page": page, "error": failure}
                queued = _categories(todo)
                todo = [child for child in children if child not in queued] + todo[1:]
                crawl.next_page = 0
            elif capped:
                log.warning(
                    "category %s reaches AH's result cap; crawling its children", taxonomy_id
                )
                queued = _categories(todo)
                new = [child for child in children if child not in queued]
                if not ah_children:
                    # AH did not list the children, so the stored ones may be only some of
                    # them, or there are none to read instead: the category itself is read as
                    # far as AH lets it be.
                    todo = [split or entry, *new, *todo[1:]]
                    crawl.next_page = page + 1
                else:
                    todo = new + todo[1:]
                    crawl.next_page = 0
            elif found.listed == 0 or (page + 1) * ah_catalogue.PAGE_SIZE >= reported:
                if found.total >= ah_catalogue.RESULT_CAP and split is not None:
                    todo, failed = await _end_paging(
                        session, todo, split, reported, page + 1, BEYOND_CAP
                    )
                elif found.total >= ah_catalogue.RESULT_CAP:
                    # The category was read by itself up to AH's cap; what lies beyond it
                    # was not read, so its products must not be marked gone.
                    log.warning(
                        "catalogue crawl read category %s only up to AH's result cap", taxonomy_id
                    )
                    failed = {"category": taxonomy_id, "page": page + 1, "error": BEYOND_CAP}
                    todo = todo[1:]
                else:
                    todo = todo[1:]
                crawl.next_page = 0
            else:
                todo = [split or entry, *todo[1:]]
                crawl.next_page = page + 1
            if failed is not None:
                crawl.failed = [*crawl.failed, failed]
        crawl.todo = todo
        crawl.requests += requests
        crawl.products += stored
        crawl.last_run_at = now
        crawl.last_error = None
        crawl.stalls = 0
        gone = await _finish(session, crawl, now) if not todo else None
        return stored, gone, failed["error"] if failed is not None else None


async def _store_search(
    crawl_id: int,
    search: str,
    page: int,
    found: CataloguePage,
    now: datetime,
    *,
    requests: int = 1,
    refused: bool = False,
) -> tuple[int, int | None, str | None]:
    """Store one page of a split's search and move the split on.

    The search is done after its last page within the split's reach. A search that matches
    more products than that, or whose page AH refuses, is followed by narrower searches.

    :param search: The search the page belongs to.
    :param found: The products of the page; an empty page ends the search.
    :param requests: How many requests it took to read the page.
    :param refused: AH refused the page; paging is taken to reach only up to it.
    :return: How many products were stored, how many were marked gone when the crawl finished
        (None while it goes on), and the error of the failed page recorded when the split's
        searches ran out before it found all products.
    """
    async with system_session() as session:
        crawl = await session.get(CatalogueCrawl, crawl_id, with_for_update=True)
        if crawl is None:
            return 0, None, None
        stored = await store_page(session, found.items, now)
        todo: list[Entry] = list(crawl.todo)
        entry = todo[0] if todo else None
        failed: dict[str, Any] | None = None
        if (
            isinstance(entry, dict)
            and "queries" in entry
            and entry["at"] < len(entry["queries"])
            and entry["queries"][entry["at"]] == search
            and crawl.next_page == page
        ):
            split = _seen(entry, found)
            if refused and page > 0:
                split["reach"] = min(split["reach"], page * ah_catalogue.PAGE_SIZE)
            reach = split["reach"]
            words, counted = dict(split["words"]), split["counted"]
            if found.total > reach:
                for item in found.items:
                    for word in title_words(item.title):
                        words[word] = words.get(word, 0) + 1
                counted += len(found.items)
            limit = min(found.total, reach)
            if refused or found.listed == 0 or (page + 1) * ah_catalogue.PAGE_SIZE >= limit:
                queries = list(split["queries"])
                if refused or found.total > reach:
                    at = split["at"] + 1
                    queries[at:at] = _narrower(search, words, counted, queries)
                split |= {"queries": queries, "at": split["at"] + 1, "words": {}, "counted": 0}
                crawl.next_page = 0
            else:
                split |= {"words": words, "counted": counted}
                crawl.next_page = page + 1
            if _complete(split):
                log.info(
                    "catalogue crawl found all %d products of category %s by %d searches",
                    split["total"],
                    split["category"],
                    split["at"],
                )
                todo = todo[1:]
                crawl.next_page = 0
            elif split["at"] >= len(split["queries"]):
                todo, failed = await _fail_split(session, todo, split)
                crawl.next_page = 0
            else:
                todo = [split, *todo[1:]]
            if failed is not None:
                crawl.failed = [*crawl.failed, failed]
        crawl.todo = todo
        crawl.requests += requests
        crawl.products += stored
        crawl.last_run_at = now
        crawl.last_error = None
        crawl.stalls = 0
        gone = await _finish(session, crawl, now) if not todo else None
        return stored, gone, failed["error"] if failed is not None else None


async def _ah_children(client: AHClient, taxonomy_id: int) -> list[int] | None:
    """Ask AH for a category's child categories.

    :return: The children, or None when AH refuses the question or does not list them.
    :raises AHError: If AH fails with anything but a GraphQL error.
    """
    try:
        data = await client.graphql(children_query(taxonomy_id))
    except AHGraphQLError:
        return None
    return parse_children(data.get("s"), taxonomy_id)


async def _read_in_parts(
    client: AHClient, taxonomy_id: int, page: int, error: AHGraphQLError
) -> tuple[CataloguePage, int, str | None]:
    """Ask again for a refused page as SPLIT smaller pages covering the same products.

    :param error: The error AH answered the whole page with.
    :return: The products of the parts that worked, how many requests it took, and the
        error text when any part failed (None when all worked). The total is that of the
        first part that worked, else 0.
    :raises AHError: If a part fails with anything but a GraphQL error.
    :raises AHFormatError: If a part has no total or product list.
    """
    size = max(1, ah_catalogue.PAGE_SIZE // ah_catalogue.SPLIT)
    parts = ah_catalogue.PAGE_SIZE // size
    items: list[CatalogueItem] = []
    total: int | None = None
    listed = 0
    message = error_message(error)
    failed = False
    for index in range(parts):
        try:
            data = await client.graphql(catalogue_query(taxonomy_id, page * parts + index, size))
        except AHGraphQLError as part_error:
            failed = True
            message = error_message(part_error)
            continue
        part = parse_page(data.get("s"))
        total = part.total if total is None else total
        items.extend(part.items)
        listed += part.listed
    return CataloguePage(total or 0, items, count=listed), parts, message if failed else None


async def _read_page(
    client: AHClient, crawl_id: int, entry: Entry, page: int, now: datetime
) -> tuple[int, int, int | None, str | None]:
    """Read the next page of the crawl's first todo entry and store it.

    :param entry: The entry: a category, or a split that is paged or searched.
    :param page: The page of the category or of the split's current search.
    :return: How many requests were sent, how many products were stored, how many were marked
        gone when the crawl finished (None while it goes on), and the error of the failed page
        recorded, if any.
    :raises AHError: If AH fails with anything but a GraphQL error.
    :raises AHFormatError: If a page has no total or product list.
    """
    taxonomy_id = _category(entry)
    if isinstance(entry, dict) and "queries" in entry:
        search = entry["queries"][entry["at"]]
        try:
            data = await client.graphql(*search_query(taxonomy_id, search, page))
            found, refused = parse_page(data.get("s")), False
        except AHGraphQLError:
            found, refused = CataloguePage(0, []), True
        stored, gone, failure = await _store_search(
            crawl_id, search, page, found, now, refused=refused
        )
        return 1, stored, gone, failure
    used, failure, ah_children = 1, None, None
    try:
        data = await client.graphql(catalogue_query(taxonomy_id, page))
        found = parse_page(data.get("s"))
        if page == 0 and found.total >= ah_catalogue.RESULT_CAP:
            ah_children = await _ah_children(client, taxonomy_id)
            used += 1
    except AHGraphQLError as graphql_error:
        if isinstance(entry, dict):
            # The split's searches read the refused products, so smaller pages are not tried.
            found, failure = CataloguePage(0, []), error_message(graphql_error)
        else:
            found, parts, failure = await _read_in_parts(client, taxonomy_id, page, graphql_error)
            used += parts
    stored, gone, recorded = await _store(
        crawl_id,
        taxonomy_id,
        page,
        found,
        now,
        requests=used,
        failure=failure,
        ah_children=ah_children,
    )
    return used, stored, gone, recorded


async def crawl_slice(
    client: AHClient, budget: int, now: datetime, *, interval: timedelta, new: bool = False
) -> SliceResult:
    """Run at most budget requests of the open crawl, starting one when it is due.

    :param client: A client with the anonymous session's token.
    :param budget: The most requests to send.
    :param now: The current time, stored as the time products were seen.
    :param interval: The least time between the starts of two crawls.
    :param new: Start a crawl even when the last one started less than interval ago.
    :return: What the slice did. An AH or format error stops it and is recorded on the crawl;
        a page AH answers with a GraphQL error even in smaller pieces does not.
    :raises CrawlAuthError: If AH rejects the token, also after the client refreshed it; it
        is recorded on the crawl first.
    """
    crawl_id, started = await _start(now, interval, new)
    if crawl_id is None:
        return SliceResult(skipped="not_due")
    requests = products = 0
    failed: list[str] = []
    while requests < budget:
        async with system_session() as session:
            crawl = await session.get(CatalogueCrawl, crawl_id)
            if crawl is None or crawl.finished_at is not None:
                break
            if not crawl.todo:
                gone = await _finish(session, crawl, now)
                return SliceResult(requests, products, started, True, gone, failed=tuple(failed))
            entry, page = crawl.todo[0], crawl.next_page
            stalled, last_error = crawl.stalls, crawl.last_error
        taxonomy_id = _category(entry)
        if stalled >= MAX_STALLS:
            reason = f"gave up after {stalled} stops: {last_error}"
            empty = CataloguePage(0, [])
            if isinstance(entry, dict) and "queries" in entry:
                search = entry["queries"][entry["at"]]
                await _store_search(crawl_id, search, page, empty, now, requests=0)
            else:
                await _store(crawl_id, taxonomy_id, page, empty, now, requests=0, failure=reason)
            failed.append(f"category {taxonomy_id} page {page}: {reason}")
            continue
        requests += 1
        try:
            used, stored, gone, failure = await _read_page(client, crawl_id, entry, page, now)
            requests += used - 1
        except AHAuthError as error:
            message = error_message(error)
            await _record_error(crawl_id, now, message, stalled=False)
            result = SliceResult(requests, products, started, error=message, failed=tuple(failed))
            raise CrawlAuthError(message, result) from error
        except SessionFailed as error:
            message = error_message(error)
            log.warning("catalogue crawl stopped: %s", message)
            await _record_error(crawl_id, now, message, stalled=False)
            return SliceResult(requests, products, started, error=message, failed=tuple(failed))
        except (AHError, AHFormatError) as error:
            message = error_message(error)
            log.warning("catalogue crawl stopped at category %s: %s", taxonomy_id, message)
            await _record_error(crawl_id, now, message)
            return SliceResult(requests, products, started, error=message, failed=tuple(failed))
        products += stored
        if failure is not None:
            failed.append(f"category {taxonomy_id} page {page}: {failure}")
        if gone is not None:
            return SliceResult(requests, products, started, True, gone, failed=tuple(failed))
    return SliceResult(requests, products, started, failed=tuple(failed))


async def run_slice(
    settings: Settings,
    *,
    budget: int | None = None,
    new: bool = False,
    now: datetime | None = None,
    http: httpx.AsyncClient | None = None,
) -> SliceResult:
    """Run one slice with the instance's anonymous AH session.

    :param settings: The app settings.
    :param budget: The most requests; defaults to catalogue_requests_per_day.
    :param new: Start a crawl even when the last one started less than
        catalogue_interval_days ago.
    :param now: The current time; defaults to the clock.
    :param http: Optional HTTP client for the AH requests.
    :return: What the slice did; skipped is "busy" when another slice holds the crawl's lock.
        An auth error stops the slice and is returned as its error.
    """
    now = now or datetime.now(UTC)
    budget = settings.catalogue_requests_per_day if budget is None else budget
    try:
        async with named_lock(CRAWL_LOCK):
            try:
                client = await anonymous_client(settings, http=http, now=now)
            except AHError as error:
                message = error_message(error)
                crawl_id, _ = await _start(now, _interval(settings), new)
                if crawl_id is not None:
                    await _record_error(crawl_id, now, message, stalled=False)
                return SliceResult(error=message)
            try:
                return await crawl_slice(client, budget, now, interval=_interval(settings), new=new)
            except CrawlAuthError as error:
                await forget_access_token()
                return error.result
            finally:
                await client.aclose()
    except LockBusy:
        return SliceResult(skipped="busy")


def _interval(settings: Settings) -> timedelta:
    return timedelta(days=settings.catalogue_interval_days)


async def _due(now: datetime, interval: timedelta) -> bool:
    """Tell whether a daily slice should run.

    It should when a crawl is open and no slice ran today, or when none is open, no slice ran
    today and the last crawl started at least interval ago.
    """
    async with system_session() as session:
        crawl = (
            await session.execute(
                select(CatalogueCrawl).where(CatalogueCrawl.finished_at.is_(None))
            )
        ).scalar_one_or_none()
        if crawl is not None:
            last = crawl.last_run_at
            return (
                last is None or last.astimezone(AMSTERDAM).date() < now.astimezone(AMSTERDAM).date()
            )
        started = await _last_started(session)
        ran = await session.scalar(select(func.max(CatalogueCrawl.last_run_at)))
        if ran is not None and ran.astimezone(AMSTERDAM).date() >= now.astimezone(AMSTERDAM).date():
            return False
        return started is None or started <= now - interval


async def run_daily_slice(settings: Settings, now: datetime) -> SliceResult | None:
    """Run the day's slice, for the worker.

    Nothing runs when the crawl is disabled, before the sync hour (Amsterdam time), when a
    slice of the open crawl already ran today, or when no crawl is open and the last one
    started less than catalogue_interval_days ago.

    :param settings: The app settings.
    :param now: The current time.
    :return: What the slice did, or None when nothing ran.
    """
    if not settings.catalogue_enabled:
        return None
    local = now.astimezone(AMSTERDAM)
    if local < datetime.combine(local.date(), time(settings.sync_hour), tzinfo=AMSTERDAM):
        return None
    if not await _due(now, _interval(settings)):
        return None
    return await run_slice(settings, now=now)
