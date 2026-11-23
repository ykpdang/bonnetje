"""Command-line tools for operators. Settings come from the BONNETJE_* environment variables.

python -m bonnetje.cli rebuild [--user <uuid>] [--quarantine-format <format id>]
    Rebuild receipts and products from their stored AH responses and print what was done.

python -m bonnetje.cli check-ah --user <uuid>
    Fetch one receipt and one product with that user's AH account and print OK, or the
    problems, one per line. The exit code is 0 for OK and 1 otherwise. It refuses to run
    while a sync of that user is queued or running.

python -m bonnetje.cli refetch [--user <uuid>]
    Fetch the details of receipts stored in an older format again with the current format,
    then fetch again the products on the user's receipts that are stored in an older format
    or past their refetch interval. It runs for one user or every user with a usable AH
    account and prints what was done per user. It stops for a user when a sync of that user
    needs the account or an error occurs; the exit code is then 1, and running it again
    continues where it stopped. refetch-receipts is another name for the same command.

python -m bonnetje.cli estimate-categories [--user <uuid>]
    Search AH for an estimated category, or else a suggested one, for every product without
    a category, and a suggestion for every receipt product AH cannot resolve, for one user
    or every user with a usable AH account. Products searched within the last month are
    skipped. The work goes in chunks, and it stops for a user when a sync of that user needs
    the account or AH fails. Prints what was done per user; the exit code is 1 when the
    search failed or stopped early for a user, and running it again continues.

python -m bonnetje.cli crawl-catalogue [--requests <n>] [--new]
    Run one slice of the catalogue crawl now, whether or not the crawl is enabled or a slice
    already ran today: at most n requests (default BONNETJE_CATALOGUE_REQUESTS_PER_DAY) with
    the instance's anonymous AH session, never a user's login. --new starts a new crawl when
    none is open, even if the last one started less than BONNETJE_CATALOGUE_INTERVAL_DAYS
    ago. Prints what was done; the exit code is 1 when the slice stopped on an error or
    another slice was running.

python -m bonnetje.cli setup-token
    Make a new setup token for creating the first admin, print it, and make the previous
    one stop working. The exit code is 1 when a user exists already or BONNETJE_SETUP_TOKEN
    is set (that token is the setup token then).

python -m bonnetje.cli demo-profile <user uuid> [--out <path>]
    Write the pattern file of that user's shopping, which the public demo makes up its
    receipts from (see bonnetje.demo_profile), to the path or else to stdout. Today is
    Amsterdam's. The exit code is 1 when the user does not exist or has no receipts.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Awaitable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID

from bonnetje.ah.client import AHError
from bonnetje.api.auth import make_setup_token
from bonnetje.app_settings import effective, load_saved
from bonnetje.config import get_settings
from bonnetje.db.engine import dispose_engine
from bonnetje.demo_profile import NoTrips, UnknownUser, build_profile
from bonnetje.periods import AMSTERDAM
from bonnetje.rebuild import check_ah, rebuild
from bonnetje.startup import StartupError, load_settings
from bonnetje.sync.catalogue import SliceResult, run_slice
from bonnetje.sync.estimate_command import estimate_users
from bonnetje.sync.lock import AccountBusy
from bonnetje.sync.refetch import refetch_users
from bonnetje.sync.tokens import AccountNotLinked

REFETCH_RECEIPTS = "refetch-receipts"


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    finally:
        await dispose_engine()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m bonnetje.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    rebuild_parser = commands.add_parser("rebuild", help="rebuild receipts and products from the stored AH responses")
    rebuild_parser.add_argument("--user", type=UUID, help="only this user (default: all users)")
    rebuild_parser.add_argument(
        "--quarantine-format",
        help="also parse the quarantined responses with this format, e.g. receipt.gql.2",
    )
    check_parser = commands.add_parser("check-ah", help="check that AH's responses still fit the current formats")
    check_parser.add_argument("--user", type=UUID, required=True, help="whose AH account to use")
    refetch_parser = commands.add_parser(
        "refetch",
        aliases=[REFETCH_RECEIPTS],
        help="fetch receipts and products stored in an older format again",
    )
    refetch_parser.add_argument("--user", type=UUID, help="only this user (default: all users)")
    estimate_parser = commands.add_parser(
        "estimate-categories", help="search AH for categories of products without one"
    )
    estimate_parser.add_argument("--user", type=UUID, help="only this user (default: all users)")
    crawl_parser = commands.add_parser("crawl-catalogue", help="run one slice of the crawl of AH's product range")
    crawl_parser.add_argument("--requests", type=int, help="the most requests to send")
    crawl_parser.add_argument("--new", action="store_true", help="start a new crawl even if the last is recent")
    commands.add_parser("setup-token", help="make a new token for creating the first admin")
    demo_parser = commands.add_parser("demo-profile", help="write the pattern file the public demo is made from")
    demo_parser.add_argument("user", type=UUID, help="whose shopping to describe")
    demo_parser.add_argument("--out", type=Path, help="the file to write (default: stdout)")
    return parser


def _demo_profile(user: UUID, out: Path | None) -> int:
    today = datetime.now(AMSTERDAM).date()
    try:
        profile = asyncio.run(_run(build_profile(user, today)))
    except (UnknownUser, NoTrips) as error:
        print(error, file=sys.stderr)
        return 1
    text = json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8")
    return 0


def _setup_token() -> int:
    if get_settings().setup_token:
        print("BONNETJE_SETUP_TOKEN is set; that is the setup token", file=sys.stderr)
        return 1
    token = asyncio.run(_run(make_setup_token(replace=True)))
    if token is None:
        print("this instance has users already, so it needs no setup token", file=sys.stderr)
        return 1
    print(token)
    return 0


async def _crawl_slice(budget: int | None, new: bool) -> SliceResult:
    """Run one slice of the catalogue crawl with the settings in force.

    :param budget: The most requests to send, or None for catalogue_requests_per_day.
    :param new: Start a new crawl even if the last is recent.
    :return: What the slice did.
    """
    settings = effective(get_settings(), await load_saved())
    return await run_slice(settings, budget=budget, new=new)


def _crawl(budget: int | None, new: bool) -> int:
    if budget is not None and budget < 1:
        print("--requests must be at least 1", file=sys.stderr)
        return 1
    result = asyncio.run(_run(_crawl_slice(budget, new)))
    print(", ".join(f"{k}: {v}" for k, v in asdict(result).items() if k != "failed"))
    for failure in result.failed:
        print(f"failed: {failure}")
    if result.skipped == "not_due":
        print("the last crawl is still recent; use --new to start one", file=sys.stderr)
    stopped = result.error is not None or result.skipped == "busy"
    return 1 if stopped or result.failed else 0


def _estimate(user: UUID | None) -> int:
    try:
        results = asyncio.run(_run(estimate_users(get_settings(), user)))
    except AccountNotLinked:
        print(f"user {user} has no AH account linked", file=sys.stderr)
        return 1
    except (AccountBusy, AHError) as error:
        print(f"estimate-categories failed: {error}", file=sys.stderr)
        return 1
    failed = stopped = False
    for user_id, stats in results:
        if isinstance(stats, str):
            print(f"user {user_id}: failed: {stats}")
            failed = True
        else:
            print(f"user {user_id}: " + ", ".join(f"{k}: {v}" for k, v in asdict(stats).items()))
            failed = failed or stats.error is not None
            stopped = stopped or stats.remaining > 0
    if stopped:
        print("searches are left; run the command again later", file=sys.stderr)
    return 1 if failed or stopped else 0


def _refetch(user: UUID | None) -> int:
    try:
        results = asyncio.run(_run(refetch_users(get_settings(), user)))
    except AccountNotLinked:
        print(f"user {user} has no AH account linked", file=sys.stderr)
        return 1
    except AHError as error:
        print(f"refetch failed: {error}", file=sys.stderr)
        return 1
    stopped = failed = False
    for user_id, stats in results:
        print(f"user {user_id}: " + ", ".join(f"{k}: {v}" for k, v in asdict(stats).items()))
        stopped = stopped or stats.remaining > 0 or stats.products_remaining > 0
        failed = failed or stats.error is not None
    if stopped:
        print("a sync needed the account; run the command again later", file=sys.stderr)
    return 1 if stopped or failed else 0


def main(argv: list[str] | None = None) -> int:
    """Run one command.

    :param argv: The arguments after the program name; defaults to sys.argv.
    :return: The exit code; 1 when the settings are invalid, with the variables named.
    """
    args = _parser().parse_args(argv)
    try:
        load_settings()
    except StartupError as error:
        print(error, file=sys.stderr)
        return 1
    if args.command == "rebuild":
        try:
            stats = asyncio.run(_run(rebuild(args.user, quarantine_format=args.quarantine_format)))
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        for name, value in asdict(stats).items():
            print(f"{name}: {value}")
        return 0
    if args.command in ("refetch", REFETCH_RECEIPTS):
        return _refetch(args.user)
    if args.command == "estimate-categories":
        return _estimate(args.user)
    if args.command == "crawl-catalogue":
        return _crawl(args.requests, args.new)
    if args.command == "setup-token":
        return _setup_token()
    if args.command == "demo-profile":
        return _demo_profile(args.user, args.out)
    try:
        problems = asyncio.run(_run(check_ah(args.user, get_settings())))
    except AccountNotLinked:
        print(f"user {args.user} has no AH account linked", file=sys.stderr)
        return 1
    except AccountBusy as error:
        print(f"check-ah refused: {error}", file=sys.stderr)
        return 1
    except AHError as error:
        print(f"check-ah failed: {error}", file=sys.stderr)
        return 1
    print("\n".join(problems) if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
