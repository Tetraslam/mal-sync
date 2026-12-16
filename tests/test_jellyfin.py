import json
from pathlib import Path

import httpx
import pytest

from mal_sync.config import load_config
from mal_sync.jellyfin import (
    JellyfinClient,
    JellyfinError,
    aggregate_history,
    consecutive_progress,
    number_ranges,
)

FIXTURES = Path(__file__).parent / "fixtures" / "jellyfin"
USER_ID = "00000000000000000000000000000002"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def fixture_handler(requests: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        params = request.url.params
        if request.url.path == "/Users":
            return httpx.Response(200, json=fixture("users"), request=request)
        if request.url.path == "/UserViews":
            return httpx.Response(200, json=fixture("user_views"), request=request)
        if request.url.path == "/Items" and params.get("Ids"):
            return httpx.Response(200, json=fixture("parents"), request=request)
        if request.url.path == "/Items" and params.get("Filters") == "IsPlayed":
            return httpx.Response(200, json=fixture("played_episodes"), request=request)
        if request.url.path == "/Items" and params.get("Filters") == "IsResumable":
            return httpx.Response(200, json=fixture("resumable_episodes"), request=request)
        return httpx.Response(404, request=request)

    return handler


def client_with(handler, **kwargs) -> JellyfinClient:
    return JellyfinClient(
        "http://jellyfin.test",
        "secret-key",
        kwargs.pop("user", "TetraSlam"),
        client=httpx.Client(
            transport=httpx.MockTransport(handler), base_url="http://jellyfin.test"
        ),
        anilist=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500))),
        **kwargs,
    )


def by_title(history) -> dict:
    return {(series.title, series.season_title): series for series in history}


def test_recorded_history_is_reduced_to_season_progress() -> None:
    requests: list[httpx.Request] = []
    history = client_with(fixture_handler(requests)).history()
    shows = by_title(history)

    assert shows[("Grand Blue Dreaming", "Season 1")].episodes_watched == 6
    assert shows[("Rascal Does Not Dream of Bunny Girl Senpai", "Season 1")].episodes_watched == 1
    assert shows[("House", "Season 1")].episodes_watched == 3
    grand_blue = shows[("Grand Blue Dreaming", "Season 1")]
    assert grand_blue.source == "jellyfin"
    assert grand_blue.series_id == "92cdd5380cc857096f25a7f0d82b34e5"
    assert grand_blue.last_watched_at.startswith("2026-09-02T07:35")
    assert grand_blue.external_ids["series"]["Tvdb"] == "343913"
    assert grand_blue.mal_id is None
    assert not grand_blue.needs_review

    dangers = shows[("The Dangers in My Heart", "Season 1")]
    assert dangers.episodes_watched == 0
    assert dangers.needs_review
    assert dangers.notes == ("Partially watched and not counted: episode 1 (76%).",)

    assert [series.last_watched_at for series in history] == sorted(
        (series.last_watched_at for series in history), reverse=True
    )
    assert all(
        request.headers["Authorization"] == 'MediaBrowser Client="mal-sync", Token="secret-key"'
        for request in requests
    )
    played = next(r for r in requests if r.url.params.get("Filters") == "IsPlayed")
    assert played.url.params["userId"] == USER_ID
    assert played.url.params["IncludeItemTypes"] == "Episode"
    assert "ParentId" not in played.url.params


def test_fixtures_hold_no_credentials() -> None:
    for path in FIXTURES.glob("*.json"):
        text = path.read_text()
        assert "Token" not in text and "AccessToken" not in text and "ServerId" not in text


def test_configured_libraries_scope_the_episode_queries() -> None:
    requests: list[httpx.Request] = []
    client_with(fixture_handler(requests), libraries=("shows",)).history()
    episode_requests = [r for r in requests if r.url.params.get("Filters")]
    assert {r.url.params["ParentId"] for r in episode_requests} == {
        "a656b907eb3a73532e40e44b968d0225"
    }


def test_unknown_library_lists_the_available_ones() -> None:
    with pytest.raises(JellyfinError, match="Available: Movies, Shows, YouTube"):
        client_with(fixture_handler([]), libraries=("Anime",)).history()


def test_unknown_user_is_an_error() -> None:
    with pytest.raises(JellyfinError, match="no user named 'nobody'"):
        client_with(fixture_handler([]), user="nobody").history()


def test_rejected_api_key_is_explained() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, request=request)

    with pytest.raises(JellyfinError, match="rejected the API key"):
        client_with(handler).history()


def test_episode_queries_page_until_total() -> None:
    starts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["StartIndex"])
        starts.append(str(start))
        items = [{"Id": str(n)} for n in range(start, min(start + 200, 250))]
        return httpx.Response(200, json={"Items": items, "TotalRecordCount": 250}, request=request)

    assert len(client_with(handler).episodes(USER_ID, None, "IsPlayed")) == 250
    assert starts == ["0", "200"]


def episode(number: int, season: int = 1, *, end: int | None = None, **extra) -> dict:
    item = {
        "SeriesId": "series",
        "SeriesName": "Show",
        "SeasonId": f"season-{season}",
        "SeasonName": f"Season {season}",
        "ParentIndexNumber": season,
        "IndexNumber": number,
        "UserData": {"Played": True, "LastPlayedDate": f"2026-01-{number:02d}T00:00:00Z"},
    }
    if end:
        item["IndexNumberEnd"] = end
    item.update(extra)
    return item


def test_progress_stops_at_the_first_gap() -> None:
    history = aggregate_history([episode(1), episode(2), episode(3), episode(5)], [], {})
    assert history[0].episodes_watched == 3
    assert history[0].needs_review
    assert history[0].notes[0].startswith("Counted up to episode 3: episode(s) 4 ")


def test_multi_episode_files_count_every_episode() -> None:
    history = aggregate_history([episode(1, end=2), episode(3)], [], {})
    assert history[0].episodes_watched == 3
    assert not history[0].needs_review


def test_specials_are_not_counted_and_seasons_stay_separate() -> None:
    history = aggregate_history(
        [episode(1), episode(1, season=0), episode(1, season=2), episode(2, season=2)], [], {}
    )
    seasons = {series.season_title: series for series in history}
    assert set(seasons) == {"Season 1", "Season 2"}
    assert seasons["Season 1"].episodes_watched == 1
    assert seasons["Season 2"].episodes_watched == 2
    assert "1 watched special(s) from season 0 are not counted." in seasons["Season 1"].notes
    assert any(
        "may not line up with a single MAL entry" in note for note in seasons["Season 2"].notes
    )


def test_partial_episode_after_progress_is_noted_but_not_counted() -> None:
    partial = episode(3, UserData={"PlayedPercentage": 40.2, "LastPlayedDate": "2026-02-01"})
    history = aggregate_history([episode(1), episode(2)], [partial], {})
    assert history[0].episodes_watched == 2
    assert not history[0].needs_review
    assert history[0].notes == ("Partially watched and not counted: episode 3 (40%).",)
    assert history[0].last_watched_at == "2026-02-01"


def test_series_level_anime_ids_only_identify_the_first_season() -> None:
    parents = {
        "series": {"ProviderIds": {"MyAnimeList": "100"}},
        "season-3": {"ProviderIds": {"MyAnimeList": "300"}},
    }
    client = JellyfinClient("http://x", "key", "user")
    history = aggregate_history(
        [episode(1), episode(1, season=2), episode(1, season=3)], [], parents, client.mal_id_for
    )
    seasons = {series.season_title: series.mal_id for series in history}
    assert seasons == {"Season 1": 100, "Season 2": None, "Season 3": 300}


def test_anilist_ids_are_mapped_to_mal_once() -> None:
    queries: list[dict] = []

    def anilist(request: httpx.Request) -> httpx.Response:
        queries.append(json.loads(request.content))
        return httpx.Response(200, json={"data": {"Media": {"idMal": 37105}}}, request=request)

    client = JellyfinClient(
        "http://x",
        "key",
        "user",
        anilist=httpx.Client(transport=httpx.MockTransport(anilist)),
    )
    assert client.mal_id_for({"AniList": "100922", "Tvdb": "343913"}) == 37105
    assert client.mal_id_for({"AniList": "100922"}) == 37105
    assert client.mal_id_for({"Tvdb": "343913", "AniDB": "13640"}) is None
    assert [query["variables"] for query in queries] == [{"id": 100922}]


def test_progress_helpers() -> None:
    assert consecutive_progress({2, 3}) == 0
    assert consecutive_progress({1, 2, 3, 7}) == 3
    assert number_ranges({4, 5, 6, 9}) == "4-6, 9"


def test_jellyfin_settings_are_loaded(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "jellyfin_url": "http://127.0.0.1:8096/",
                "jellyfin_api_key": "optional; a Jellyfin API key",
                "jellyfin_user": "viewer",
                "jellyfin_libraries": ["Anime", " "],
            }
        )
    )
    monkeypatch.setenv("JELLYFIN_API_KEY", "key")
    config = load_config(path)
    assert config.jellyfin_url == "http://127.0.0.1:8096"
    assert config.jellyfin_api_key == "key"
    assert config.jellyfin_user == "viewer"
    assert config.jellyfin_libraries == ("Anime",)
    monkeypatch.setenv("JELLYFIN_LIBRARIES", "Anime, Anime Movies")
    assert load_config(path).jellyfin_libraries == ("Anime", "Anime Movies")
