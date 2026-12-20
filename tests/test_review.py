from mal_sync.models import HistorySeries, MalCandidate, MalListEntry
from mal_sync.review import build_changes, build_review_item


def show(episodes: int, *, include: bool = True, mal_id: int | None = 1) -> dict:
    return {
        "include": include,
        "crunchyroll_title": "Show",
        "episodes_watched": episodes,
        "mal_id": mal_id,
        "candidates": [{"id": 1, "title": "Show", "num_episodes": 12}],
    }


def test_changes_never_reduce_mal_progress() -> None:
    current = {1: MalListEntry(1, "Show", "watching", 8)}
    changes, errors = build_changes([show(5)], current)
    assert changes == []
    assert errors == []


def test_completed_when_all_episodes_watched() -> None:
    changes, errors = build_changes([show(12)], {})
    assert errors == []
    assert changes[0].new_status == "completed"


def test_equal_progress_can_correct_status() -> None:
    current = {1: MalListEntry(1, "Show", "watching", 12)}
    changes, errors = build_changes([show(12)], current)
    assert errors == []
    assert changes[0].new_status == "completed"


def test_unresolved_included_show_is_an_error() -> None:
    changes, errors = build_changes([show(3, mal_id=None)], {})
    assert changes == []
    assert errors == ["Show: choose a mal_id or exclude it"]


def test_excluded_show_is_ignored() -> None:
    changes, errors = build_changes([show(3, include=False, mal_id=None)], {})
    assert changes == []
    assert errors == []


def test_unresolved_review_item_is_excluded() -> None:
    series = HistorySeries("cr-id", "Show", "Season 1", 3)
    candidate = MalCandidate(1, "Different Show", score=0.5)
    item = build_review_item(series, [candidate])
    assert item["mal_id"] is None
    assert item["include"] is False


def test_sources_sharing_a_mal_entry_use_the_furthest_progress() -> None:
    crunchyroll = show(9)
    jellyfin = {**show(4), "source": "jellyfin", "jellyfin_title": "Show"}
    changes, errors = build_changes([crunchyroll, jellyfin], {})
    assert errors == []
    assert [(change.anime_id, change.new_episodes) for change in changes] == [(1, 9)]


def test_jellyfin_title_names_unresolved_entries() -> None:
    entry = {"source": "jellyfin", "jellyfin_title": "Grand Blue", "mal_id": None}
    assert build_changes([entry], {})[1] == ["Grand Blue: choose a mal_id or exclude it"]


def test_review_item_records_source_notes_and_ids() -> None:
    series = HistorySeries(
        "jf-id",
        "Show",
        "Season 2",
        3,
        source="jellyfin",
        external_ids={"series": {"Tvdb": "1"}},
        notes=("check me",),
    )
    item = build_review_item(series, [MalCandidate(1, "Show Season 2", num_episodes=12, score=1)])
    assert item["source"] == "jellyfin"
    assert item["jellyfin_id"] == "jf-id"
    assert item["jellyfin_title"] == "Show"
    assert "crunchyroll_id" not in item
    assert item["external_ids"] == {"series": {"Tvdb": "1"}}
    assert item["notes"] == ["check me"]
    assert item["include"] is True


def test_uncertain_progress_is_excluded_even_when_matched() -> None:
    series = HistorySeries("id", "Show", "Season 1", 3, needs_review=True)
    item = build_review_item(series, [MalCandidate(1, "Show", score=1.0)])
    assert item["mal_id"] == 1
    assert item["include"] is False


def test_more_episodes_than_the_mal_entry_is_flagged() -> None:
    series = HistorySeries("id", "Show", "Season 1", 30, source="jellyfin")
    item = build_review_item(series, [MalCandidate(1, "Show", num_episodes=12, score=1.0)])
    assert item["include"] is False
    assert "selected MAL entry has 12" in item["notes"][-1]
