# mal-sync

Fetch your Crunchyroll or Jellyfin watch history, review exactly what belongs on MyAnimeList, then apply only confirmed progress updates.

The workflow is deliberately split in two:

1. `mal-sync fetch` creates an editable `review.json`.
2. Delete unwanted show objects or set `"include": false`.
3. Resolve uncertain matches by choosing a `mal_id` from the included candidates.
4. `mal-sync apply` prints the exact MAL changes and asks before writing anything.

The tool never lowers existing MAL episode progress. It marks a show completed only when the watched episode reaches MAL's known episode count; otherwise it uses `watching`.

## Install

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run mal-sync init
```

This creates `~/.config/mal-sync/config.json` with mode `0600`.

## Credentials

### MyAnimeList

1. Register an API client at <https://myanimelist.net/apiconfig>.
2. Add `http://localhost:8766/callback` as its redirect URI.
3. Put its client ID and secret in the generated config.
4. Run `uv run mal-sync login` and authorize it in the opened browser.

Tokens are refreshed and stored at `~/.config/mal-sync/mal-token.json`.

### Crunchyroll

Sign in at <https://www.crunchyroll.com> in Zen, Firefox, Chromium, Chrome, or Brave. `mal-sync fetch` finds that browser session and exchanges it for a short-lived API token automatically. If the token expires during a run, the request is refreshed and retried once.

Set `crunchyroll_browser` to `auto` (the default), `zen`, `firefox`, `chromium`, `chrome`, or `brave`. No Crunchyroll token or account ID belongs in the config. You can use environment variables instead of the config file: `CRUNCHYROLL_BROWSER`, `MAL_CLIENT_ID`, `MAL_CLIENT_SECRET`, and `MAL_REDIRECT_URI`.

Crunchyroll has no public history API. This integration uses its website session and may need updates when Crunchyroll changes its authentication flow.

### Jellyfin

Create an API key in Jellyfin under Dashboard > API Keys, then add it to the config with the server URL and the Jellyfin user whose history you want:

```json
{
  "jellyfin_url": "http://127.0.0.1:8096",
  "jellyfin_api_key": "…",
  "jellyfin_user": "your-jellyfin-name",
  "jellyfin_libraries": ["Anime"]
}
```

`jellyfin_libraries` is optional. Without it every library is read, so live-action shows end up in the review file as unresolved entries; naming your anime libraries keeps them out. The environment variables `JELLYFIN_URL`, `JELLYFIN_API_KEY`, `JELLYFIN_USER`, and `JELLYFIN_LIBRARIES` (comma-separated) work too. Fetching only reads from Jellyfin.

Progress is counted per Jellyfin season as the highest episode N with episodes 1 through N all marked played. Partially watched episodes and specials (season 0) are never counted; they appear in the entry's `notes`. Entries with a gap in watched episodes, or with only a partially watched episode, are excluded by default until you check them.

Jellyfin seasons follow TVDB, which does not always line up with MAL's one-entry-per-season split: a long Jellyfin season can span several MAL entries, and a later season can be numbered differently on MAL. Season 2 and later carry a note saying so, and an entry whose progress exceeds the selected MAL entry's episode count is excluded with a note. If a series or season has a MyAnimeList or AniList provider id (for example from the Jellyfin AniList plugin), that entry is selected directly; AniList ids are mapped to MAL through AniList's public API. Series-level ids are only applied to season 1. Other ids such as TVDB and AniDB are copied into `external_ids` to help you choose by hand, and matching falls back to title search.

## Use

```bash
# Fetch all history, query MAL, and create review.json
uv run mal-sync fetch

# Use Jellyfin instead, or repeat --source to fetch both
uv run mal-sync fetch --source jellyfin
uv run mal-sync fetch --source crunchyroll --source jellyfin

# Inspect the resulting changes without writing to MAL
uv run mal-sync apply review.json --dry-run

# Preview, confirm, and update MAL
uv run mal-sync apply review.json
```

Each review entry includes its `source`, the show's title and progress there, an `include` switch, the selected `mal_id`, and up to five ranked MAL candidates. Automatic selection only happens for high-confidence title matches; unresolved shows default to `"include": false`.

The review file is reusable. A later `fetch` preserves existing matches and manual choices, updates episode progress, and queries MAL only for new or previously failed entries. Requests are paced and retried when MAL throttles them. You can keep the file outside the repository or generate a named snapshot with `mal-sync fetch --output my-history.json`.

Sources share one review file. Fetching one source leaves entries from the others untouched, so `fetch --source jellyfin` adds Jellyfin history next to an existing Crunchyroll review. When several entries select the same MAL anime, `apply` uses the furthest progress among them.

## Development

```bash
uv run ruff check .
uv run pytest
```

Jellyfin tests replay recorded API responses from `tests/fixtures/jellyfin`. The Crunchyroll integration is undocumented and may need endpoint or response-field updates when Crunchyroll changes its site.
