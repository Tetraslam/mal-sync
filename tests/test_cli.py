import json

from mal_sync import cli
from mal_sync.cli import matching_title, parser, review_key
from mal_sync.models import HistorySeries, MalCandidate


def test_generic_season_title_is_combined_with_series() -> None:
    assert matching_title("Mushoku Tensei", "Season 3") == "Mushoku Tensei Season 3"


def test_descriptive_season_title_is_used_directly() -> None:
    assert matching_title("Show", "Show: The Final Season") == "Show: The Final Season"


def test_generic_season_suffix_is_dropped_if_query_would_be_too_long() -> None:
    title = "I Made Friends with the Second Prettiest Girl in My Class"
    assert matching_title(title, "Season 1") == title


def test_first_generic_season_searches_series_title() -> None:
    assert matching_title("Grand Blue Dreaming", "Season 1") == "Grand Blue Dreaming"


def test_review_key_separates_seasons() -> None:
    assert review_key({"crunchyroll_id": "show", "season_title": "Season 2"}) == (
        "crunchyroll",
        "show",
        "Season 2",
    )


def test_review_key_separates_sources() -> None:
    assert review_key(
        {"source": "jellyfin", "jellyfin_id": "show", "season_title": "Season 2"}
    ) == ("jellyfin", "show", "Season 2")


class StubMal:
    def __init__(self) -> None:
        self.searches: list[str] = []
        self.lookups: list[int] = []

    def anime(self, anime_id: int) -> MalCandidate:
        self.lookups.append(anime_id)
        return MalCandidate(anime_id, "Grand Blue", num_episodes=12, score=1.0)

    def search(self, title: str) -> list[MalCandidate]:
        self.searches.append(title)
        return [MalCandidate(2, title, num_episodes=12, score=1.0)]


def test_parser_defaults_to_crunchyroll_and_repeats_sources() -> None:
    assert parser().parse_args(["fetch"]).sources is None
    args = parser().parse_args(["fetch", "--source", "jellyfin", "--source", "crunchyroll"])
    assert args.sources == ["jellyfin", "crunchyroll"]


def test_jellyfin_fetch_merges_into_existing_review(tmp_path, monkeypatch) -> None:
    output = tmp_path / "review.json"
    crunchyroll_entry = {
        "include": True,
        "crunchyroll_id": "cr",
        "crunchyroll_title": "Older Show",
        "season_title": "Older Show",
        "episodes_watched": 4,
        "last_watched_at": "2025-01-01",
        "mal_id": 5,
        "candidates": [{"id": 5, "title": "Older Show", "num_episodes": 12}],
    }
    output.write_text(json.dumps({"shows": [crunchyroll_entry]}))
    history = [
        HistorySeries(
            "jf", "Grand Blue Dreaming", "Season 1", 6, "2026-09-02", "jellyfin", mal_id=37105
        ),
        HistorySeries("jf", "Grand Blue Dreaming", "Season 2", 2, "2026-09-03", "jellyfin"),
    ]
    mal = StubMal()
    monkeypatch.setattr(cli, "load_config", lambda: None)
    monkeypatch.setattr(cli, "source_history", lambda source, config: history)
    monkeypatch.setattr(cli, "mal_client", lambda: mal)

    cli.fetch(output, ["jellyfin"])
    shows = json.loads(output.read_text())["shows"]

    assert [show.get("jellyfin_title", show.get("crunchyroll_title")) for show in shows] == [
        "Grand Blue Dreaming",
        "Grand Blue Dreaming",
        "Older Show",
    ]
    assert shows[2] == crunchyroll_entry
    assert (shows[1]["mal_id"], shows[1]["include"]) == (37105, True)
    assert mal.lookups == [37105]
    assert mal.searches == ["Grand Blue Dreaming Season 2"]

    history[0] = HistorySeries(
        "jf", "Grand Blue Dreaming", "Season 1", 8, "2026-09-04", "jellyfin", mal_id=37105
    )
    cli.fetch(output, ["jellyfin"])
    shows = json.loads(output.read_text())["shows"]
    assert shows[0]["episodes_watched"] == 8
    assert mal.lookups == [37105]
    assert len(shows) == 3
