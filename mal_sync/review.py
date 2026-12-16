from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mal_sync.models import HistorySeries, MalCandidate, MalListEntry, SyncChange


def show_title(show: dict[str, Any]) -> str:
    source = show.get("source", "crunchyroll")
    return str(show.get(f"{source}_title") or show.get("crunchyroll_title") or "<untitled>")


def selected_candidate(show: dict[str, Any]) -> dict[str, Any]:
    return next(
        (
            candidate
            for candidate in show.get("candidates", [])
            if candidate.get("id") == show.get("mal_id")
        ),
        {},
    )


def flag_episode_overflow(item: dict[str, Any]) -> None:
    total = int(selected_candidate(item).get("num_episodes") or 0)
    episodes = int(item.get("episodes_watched") or 0)
    if total and episodes > total:
        item["include"] = False
        item.setdefault("notes", []).append(
            f"{episodes} episodes watched but the selected MAL entry has {total}; the source "
            "probably numbers several MAL entries as one season."
        )


def build_review_item(series: HistorySeries, candidates: list[MalCandidate]) -> dict[str, Any]:
    selected = candidates[0].id if candidates and candidates[0].score >= 0.9 else None
    item: dict[str, Any] = {
        "include": selected is not None and not series.needs_review,
        "source": series.source,
        f"{series.source}_id": series.series_id,
        f"{series.source}_title": series.title,
        "season_title": series.season_title,
        "episodes_watched": series.episodes_watched,
        "last_watched_at": series.last_watched_at,
    }
    if series.external_ids:
        item["external_ids"] = series.external_ids
    if series.notes:
        item["notes"] = list(series.notes)
    item["mal_id"] = selected
    item["candidates"] = [candidate.to_dict() for candidate in candidates[:5]]
    flag_episode_overflow(item)
    return item


def write_review(path: Path, items: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps({"shows": items}, indent=2) + "\n")


def load_review(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read review file {path}: {error}") from error
    shows = payload.get("shows")
    if not isinstance(shows, list):
        raise TypeError("Review file must contain a `shows` array.")
    return shows


def desired_status(episodes: int, total_episodes: int) -> str:
    return "completed" if total_episodes > 0 and episodes >= total_episodes else "watching"


def build_changes(
    shows: list[dict[str, Any]], current: dict[int, MalListEntry]
) -> tuple[list[SyncChange], list[str]]:
    errors: list[str] = []
    # Several sources (or seasons) can point at one MAL entry; the furthest wins.
    selected: dict[int, tuple[int, int, str]] = {}
    for show in shows:
        if not show.get("include", True):
            continue
        mal_id = show.get("mal_id")
        if not isinstance(mal_id, int) or isinstance(mal_id, bool):
            errors.append(f"{show_title(show)}: choose a mal_id or exclude it")
            continue
        candidate = selected_candidate(show)
        episodes = int(show.get("episodes_watched") or 0)
        total_episodes = int(candidate.get("num_episodes") or 0)
        if total_episodes > 0:
            episodes = min(episodes, total_episodes)
        title = str(candidate.get("title") or show_title(show))
        if mal_id not in selected or episodes > selected[mal_id][0]:
            selected[mal_id] = (episodes, total_episodes, title)

    changes: list[SyncChange] = []
    for mal_id, (episodes, total_episodes, title) in selected.items():
        new_status = desired_status(episodes, total_episodes)
        old = current.get(mal_id)
        if old and old.episodes_watched > episodes:
            continue
        if old and old.episodes_watched == episodes and old.status == new_status:
            continue
        changes.append(
            SyncChange(
                anime_id=mal_id,
                title=title,
                old_status=old.status if old else "not on list",
                old_episodes=old.episodes_watched if old else 0,
                new_status=new_status,
                new_episodes=episodes,
            )
        )
    return changes, errors


def print_changes(changes: list[SyncChange]) -> None:
    if not changes:
        print("MAL is already up to date for the selected shows.")
        return
    print("\nProposed MAL updates:\n")
    for change in changes:
        print(
            f"  {change.title}: {change.old_episodes} ({change.old_status}) -> "
            f"{change.new_episodes} ({change.new_status})"
        )
