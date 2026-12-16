from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx

from mal_sync.models import HistorySeries

PAGE_SIZE = 200
MAL_PROVIDER_KEYS = ("myanimelist", "mal")
ANILIST_PROVIDER_KEYS = ("anilist",)
ANILIST_QUERY = "query ($id: Int) { Media(id: $id, type: ANIME) { idMal } }"


class JellyfinError(RuntimeError):
    pass


def provider_id(provider_ids: dict[str, Any], keys: Iterable[str]) -> int | None:
    lowered = {str(name).lower(): value for name, value in (provider_ids or {}).items()}
    for key in keys:
        value = str(lowered.get(key) or "").strip()
        if value.isdigit():
            return int(value)
    return None


def episode_numbers(item: dict[str, Any]) -> range:
    start = item.get("IndexNumber")
    if not isinstance(start, int) or start < 1:
        return range(0)
    end = item.get("IndexNumberEnd")
    return range(start, (end if isinstance(end, int) and end > start else start) + 1)


def consecutive_progress(watched: set[int]) -> int:
    progress = 0
    while progress + 1 in watched:
        progress += 1
    return progress


def number_ranges(numbers: Iterable[int]) -> str:
    ranges: list[list[int]] = []
    for number in sorted(numbers):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in ranges)


@dataclass
class _Season:
    series_id: str
    series_title: str
    season_id: str
    season_number: int
    season_title: str
    watched: set[int] = field(default_factory=set)
    in_progress: list[str] = field(default_factory=list)
    last_watched_at: str = ""


def aggregate_history(
    played: list[dict[str, Any]],
    in_progress: list[dict[str, Any]],
    parents: dict[str, dict[str, Any]],
    mal_id_for: Callable[[dict[str, Any]], int | None] = lambda ids: None,
) -> list[HistorySeries]:
    """Turn Jellyfin episode user data into per-season progress.

    Progress is the highest episode N such that episodes 1..N of that Jellyfin
    season are all marked played. Specials (season 0) are never counted, and
    partially watched episodes only ever add notes.
    """
    seasons: dict[tuple[str, int], _Season] = {}
    specials: Counter[str] = Counter()

    def season_for(item: dict[str, Any]) -> _Season | None:
        number = item.get("ParentIndexNumber")
        series_id = str(item.get("SeriesId") or "")
        if not isinstance(number, int) or not series_id:
            return None
        if number == 0:
            specials[series_id] += 1
            return None
        key = (series_id, number)
        if key not in seasons:
            seasons[key] = _Season(
                series_id=series_id,
                series_title=str(item.get("SeriesName") or ""),
                season_id=str(item.get("SeasonId") or ""),
                season_number=number,
                season_title=str(item.get("SeasonName") or f"Season {number}"),
            )
        season = seasons[key]
        watched_at = str((item.get("UserData") or {}).get("LastPlayedDate") or "")
        season.last_watched_at = max(season.last_watched_at, watched_at)
        return season

    for item in played:
        if season := season_for(item):
            season.watched.update(episode_numbers(item))
    for item in in_progress:
        if (season := season_for(item)) and item.get("IndexNumber"):
            percent = float((item.get("UserData") or {}).get("PlayedPercentage") or 0)
            season.in_progress.append(f"{item['IndexNumber']} ({percent:.0f}%)")

    history = []
    for season in seasons.values():
        progress = consecutive_progress(season.watched)
        notes: list[str] = []
        needs_review = False
        skipped = set(range(1, max(season.watched, default=0) + 1)) - season.watched
        if skipped:
            needs_review = True
            notes.append(
                f"Counted up to episode {progress}: episode(s) {number_ranges(skipped)} "
                "of this season are not marked played in Jellyfin."
            )
        if season.in_progress:
            notes.append(
                "Partially watched and not counted: episode "
                + ", ".join(sorted(set(season.in_progress)))
                + "."
            )
            needs_review = needs_review or progress == 0
        if season.season_number > 1:
            notes.append(
                f"Jellyfin season {season.season_number} may not line up with a single MAL "
                "entry; check the match and episode count."
            )
        if specials[season.series_id]:
            notes.append(
                f"{specials[season.series_id]} watched special(s) from season 0 are not counted."
            )

        series_ids = (parents.get(season.series_id) or {}).get("ProviderIds") or {}
        season_ids = (parents.get(season.season_id) or {}).get("ProviderIds") or {}
        mal_id = mal_id_for(season_ids)
        if mal_id is None and season.season_number == 1:
            # Series-level anime ids describe the first season, never later ones.
            mal_id = mal_id_for(series_ids)
        external_ids = {
            name: {str(key): str(value) for key, value in ids.items()}
            for name, ids in (("series", series_ids), ("season", season_ids))
            if ids
        }
        history.append(
            HistorySeries(
                series_id=season.series_id,
                title=season.series_title,
                season_title=season.season_title,
                episodes_watched=progress,
                last_watched_at=season.last_watched_at,
                source="jellyfin",
                mal_id=mal_id,
                external_ids=external_ids,
                notes=tuple(notes),
                needs_review=needs_review,
            )
        )
    return sorted(history, key=lambda series: series.last_watched_at, reverse=True)


class JellyfinClient:
    def __init__(
        self,
        url: str,
        api_key: str,
        user: str,
        libraries: Iterable[str] = (),
        client: httpx.Client | None = None,
        anilist: httpx.Client | None = None,
    ):
        if not url:
            raise JellyfinError("Missing jellyfin_url in config or JELLYFIN_URL.")
        if not api_key:
            raise JellyfinError("Missing jellyfin_api_key in config or JELLYFIN_API_KEY.")
        if not user:
            raise JellyfinError("Missing jellyfin_user in config or JELLYFIN_USER.")
        self.user = user
        self.libraries = tuple(libraries)
        self.client = client or httpx.Client(base_url=url.rstrip("/"), timeout=30)
        # Jellyfin rejects X-Emby-Token on some setups; this header form always works.
        self.client.headers.update(
            {
                "Accept": "application/json",
                "Authorization": f'MediaBrowser Client="mal-sync", Token="{api_key}"',
            }
        )
        self.anilist = anilist or httpx.Client(timeout=30)
        self._anilist_cache: dict[int, int | None] = {}

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self.client.get(path, params=params)
        except httpx.HTTPError as error:
            raise JellyfinError(f"Could not reach Jellyfin: {error}") from error
        if response.status_code == 401:
            raise JellyfinError("Jellyfin rejected the API key. Check jellyfin_api_key.")
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise JellyfinError(
                f"Jellyfin request {path} failed: HTTP {response.status_code}"
            ) from error
        return response.json()

    def user_id(self) -> str:
        users = self._get("/Users")
        for user in users:
            if str(user.get("Name", "")).casefold() == self.user.casefold():
                return str(user["Id"])
        raise JellyfinError(f"Jellyfin has no user named {self.user!r}.")

    def library_ids(self, user_id: str) -> list[str | None]:
        if not self.libraries:
            return [None]
        views = self._get("/UserViews", {"userId": user_id}).get("Items", [])
        by_name = {str(view.get("Name", "")).casefold(): str(view["Id"]) for view in views}
        missing = [name for name in self.libraries if name.casefold() not in by_name]
        if missing:
            raise JellyfinError(
                f"Jellyfin has no library named {', '.join(map(repr, missing))}. "
                f"Available: {', '.join(str(view.get('Name')) for view in views)}."
            )
        return [by_name[name.casefold()] for name in self.libraries]

    def episodes(self, user_id: str, parent_id: str | None, filters: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            params: dict[str, Any] = {
                "userId": user_id,
                "Recursive": "true",
                "IncludeItemTypes": "Episode",
                "Filters": filters,
                "SortBy": "DatePlayed",
                "StartIndex": len(items),
                "Limit": PAGE_SIZE,
            }
            if parent_id:
                params["ParentId"] = parent_id
            payload = self._get("/Items", params)
            page = payload.get("Items", [])
            items.extend(page)
            total = int(payload.get("TotalRecordCount") or 0)
            if len(page) < PAGE_SIZE or len(items) >= total:
                return items

    def parents(self, user_id: str, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        unique = sorted({item_id for item_id in ids if item_id})
        found: dict[str, dict[str, Any]] = {}
        for start in range(0, len(unique), 100):
            payload = self._get(
                "/Items",
                {
                    "userId": user_id,
                    "Ids": ",".join(unique[start : start + 100]),
                    "Fields": "ProviderIds",
                },
            )
            found.update({str(item["Id"]): item for item in payload.get("Items", [])})
        return found

    def mal_id_for(self, provider_ids: dict[str, Any]) -> int | None:
        if mal_id := provider_id(provider_ids, MAL_PROVIDER_KEYS):
            return mal_id
        anilist_id = provider_id(provider_ids, ANILIST_PROVIDER_KEYS)
        if anilist_id is None:
            return None
        if anilist_id not in self._anilist_cache:
            self._anilist_cache[anilist_id] = self._mal_id_from_anilist(anilist_id)
        return self._anilist_cache[anilist_id]

    def _mal_id_from_anilist(self, anilist_id: int) -> int | None:
        try:
            response = self.anilist.post(
                "https://graphql.anilist.co",
                json={"query": ANILIST_QUERY, "variables": {"id": anilist_id}},
            )
            response.raise_for_status()
            mal_id = ((response.json().get("data") or {}).get("Media") or {}).get("idMal")
        except (httpx.HTTPError, ValueError):
            # Title search still runs, so a failed lookup only costs precision.
            return None
        return int(mal_id) if isinstance(mal_id, int) else None

    def history(self) -> list[HistorySeries]:
        user_id = self.user_id()
        played: list[dict[str, Any]] = []
        in_progress: list[dict[str, Any]] = []
        for parent_id in self.library_ids(user_id):
            played.extend(self.episodes(user_id, parent_id, "IsPlayed"))
            in_progress.extend(self.episodes(user_id, parent_id, "IsResumable"))
        parents = self.parents(
            user_id,
            (
                str(item.get(key) or "")
                for item in [*played, *in_progress]
                for key in ("SeriesId", "SeasonId")
            ),
        )
        return aggregate_history(played, in_progress, parents, self.mal_id_for)
