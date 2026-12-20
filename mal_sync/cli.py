from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from mal_sync.config import (
    CONFIG_PATH,
    MAL_TOKEN_PATH,
    Config,
    load_config,
    write_example_config,
)
from mal_sync.crunchyroll import CrunchyrollClient, CrunchyrollError
from mal_sync.jellyfin import JellyfinClient, JellyfinError
from mal_sync.mal import MalClient, MalError
from mal_sync.models import HistorySeries, MalCandidate
from mal_sync.review import (
    build_changes,
    build_review_item,
    flag_episode_overflow,
    load_review,
    print_changes,
    write_review,
)

GENERIC_SEASON_TITLE = re.compile(r"^(?:season|part)\s+\d+$", re.IGNORECASE)
FIRST_SEASON_TITLE = re.compile(r"^season\s+0*1$", re.IGNORECASE)
SOURCES = ("crunchyroll", "jellyfin")
SOURCE_NAMES = {"crunchyroll": "Crunchyroll", "jellyfin": "Jellyfin"}


def parser() -> argparse.ArgumentParser:
    command_parser = argparse.ArgumentParser(
        prog="mal-sync",
        description="Review Crunchyroll or Jellyfin history before syncing it to MAL.",
    )
    subparsers = command_parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init", help="create a private example config")
    subparsers.add_parser("login", help="authorize this tool with MAL")
    fetch = subparsers.add_parser("fetch", help="fetch history and create an editable review file")
    fetch.add_argument("--output", type=Path, default=Path("review.json"))
    fetch.add_argument(
        "--source",
        dest="sources",
        action="append",
        choices=SOURCES,
        help="history to fetch (default: crunchyroll); repeat to fetch several",
    )
    apply = subparsers.add_parser("apply", help="preview and apply an edited review file")
    apply.add_argument("review", type=Path, nargs="?", default=Path("review.json"))
    apply.add_argument("--yes", action="store_true", help="skip the final confirmation")
    apply.add_argument("--dry-run", action="store_true", help="show updates without changing MAL")
    return command_parser


def mal_client() -> MalClient:
    config = load_config()
    return MalClient(
        config.mal_client_id,
        config.mal_client_secret,
        config.mal_redirect_uri,
        MAL_TOKEN_PATH,
    )


def matching_title(series_title: str, season_title: str) -> str:
    season_title = season_title.strip()
    if FIRST_SEASON_TITLE.fullmatch(season_title):
        return series_title
    if GENERIC_SEASON_TITLE.fullmatch(season_title):
        combined = f"{series_title} {season_title}"
        return combined if len(combined) <= 64 else series_title
    return season_title or series_title


def review_key(item) -> tuple[str, str, str]:
    source = str(item.get("source") or "crunchyroll")
    return source, str(item.get(f"{source}_id", "")), str(item.get("season_title", ""))


def source_history(source: str, config: Config) -> list[HistorySeries]:
    if source == "jellyfin":
        return JellyfinClient(
            config.jellyfin_url,
            config.jellyfin_api_key,
            config.jellyfin_user,
            config.jellyfin_libraries,
        ).history()
    return CrunchyrollClient(
        config.crunchyroll_token,
        config.crunchyroll_account_id,
        config.crunchyroll_browser,
    ).history()


def find_candidates(mal: MalClient, series: HistorySeries, search_title: str) -> list[MalCandidate]:
    if series.mal_id is not None:
        try:
            return [mal.anime(series.mal_id)]
        except MalError as error:
            print(f"  warning: MAL entry {series.mal_id} failed: {error}", file=sys.stderr)
    try:
        return mal.search(search_title)
    except MalError as error:
        print(f"  warning: MAL search failed: {error}", file=sys.stderr)
        return []


def fetch(output: Path, sources: list[str] | None = None) -> None:
    sources = list(dict.fromkeys(sources or ["crunchyroll"]))
    config = load_config()
    history = [series for source in sources for series in source_history(source, config)]
    if not history:
        names = " or ".join(SOURCE_NAMES[source] for source in sources)
        print(f"{names} returned no episode history.")
        return
    mal = mal_client()
    cached = {}
    if output.exists():
        cached = {review_key(item): item for item in load_review(output)}
    # Entries from sources not fetched this time stay in the review file untouched.
    kept = [item for key, item in cached.items() if key[0] not in sources]
    items = []
    reused = 0
    for index, series in enumerate(history, 1):
        search_title = matching_title(series.title, series.season_title)
        key = (series.source, series.series_id, series.season_title)
        previous = cached.get(key)
        if previous and previous.get("candidates"):
            item = {"source": series.source, **previous}
            item.update(
                {
                    f"{series.source}_title": series.title,
                    "episodes_watched": series.episodes_watched,
                    "last_watched_at": series.last_watched_at,
                }
            )
            item.pop("notes", None)
            if series.notes:
                item["notes"] = list(series.notes)
            if not isinstance(item.get("mal_id"), int) or series.needs_review:
                item["include"] = False
            flag_episode_overflow(item)
            items.append(item)
            reused += 1
            print(f"[{index}/{len(history)}] cached {search_title}")
            continue
        print(f"[{index}/{len(history)}] matching {search_title}")
        items.append(build_review_item(series, find_candidates(mal, series, search_title)))
    items.extend(kept)
    if len(sources) > 1 or kept:
        items.sort(key=lambda item: str(item.get("last_watched_at") or ""), reverse=True)
    write_review(output, items)
    unresolved = sum(item["mal_id"] is None and not item["include"] for item in items)
    flagged = sum(bool(item.get("notes")) and not item["include"] for item in items)
    summary = f"{reused} cached, {unresolved} unresolved and excluded"
    if flagged:
        summary += f", {flagged} with notes to check"
    if kept:
        summary += f", {len(kept)} kept from other sources"
    print(f"\nWrote {len(items)} shows to {output} ({summary}).")
    print("Delete unwanted show objects or set `include` to false, then run:")
    print(f"  mal-sync apply {output}")


def apply_review(path: Path, yes: bool, dry_run: bool) -> None:
    mal = mal_client()
    shows = load_review(path)
    changes, errors = build_changes(shows, mal.anime_list())
    if errors:
        print("Resolve these entries in the review file before syncing:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        raise SystemExit(2)
    print_changes(changes)
    if not changes or dry_run:
        return
    if not yes and input("\nApply these updates to MAL? [y/N] ").strip().lower() != "y":
        print("No changes made.")
        return
    for change in changes:
        mal.update(change.anime_id, change.new_status, change.new_episodes)
        print(f"Updated {change.title}")


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    try:
        if args.command == "init":
            write_example_config()
            print(f"Created {CONFIG_PATH}")
        elif args.command == "login":
            mal_client().login()
            print(f"MAL token saved to {MAL_TOKEN_PATH}")
        elif args.command == "fetch":
            fetch(args.output, args.sources)
        elif args.command == "apply":
            apply_review(args.review, args.yes, args.dry_run)
    except (
        CrunchyrollError,
        JellyfinError,
        MalError,
        FileExistsError,
        TypeError,
        ValueError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
