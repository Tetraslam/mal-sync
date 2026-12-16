from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "mal-sync"
CONFIG_PATH = CONFIG_DIR / "config.json"
MAL_TOKEN_PATH = CONFIG_DIR / "mal-token.json"
PLACEHOLDER_PREFIXES = ("paste ", "optional;", "your ")


@dataclass(frozen=True)
class Config:
    crunchyroll_token: str = ""
    crunchyroll_account_id: str = ""
    crunchyroll_browser: str = "auto"
    mal_client_id: str = ""
    mal_client_secret: str = ""
    mal_redirect_uri: str = "http://localhost:8766/callback"
    jellyfin_url: str = ""
    jellyfin_api_key: str = ""
    jellyfin_user: str = ""
    jellyfin_libraries: tuple[str, ...] = ()


def library_names(value: Any) -> tuple[str, ...]:
    names = value.split(",") if isinstance(value, str) else value or []
    return tuple(name.strip() for name in names if str(name).strip())


def load_config(path: Path = CONFIG_PATH) -> Config:
    values: dict[str, Any] = {}
    if path.exists():
        values = json.loads(path.read_text())

    config = Config(
        crunchyroll_token=os.environ.get("CRUNCHYROLL_TOKEN", values.get("crunchyroll_token", ""))
        .removeprefix("Bearer ")
        .strip(),
        crunchyroll_account_id=os.environ.get(
            "CRUNCHYROLL_ACCOUNT_ID", values.get("crunchyroll_account_id", "")
        ).strip(),
        crunchyroll_browser=os.environ.get(
            "CRUNCHYROLL_BROWSER", values.get("crunchyroll_browser", "auto")
        ).strip(),
        mal_client_id=os.environ.get("MAL_CLIENT_ID", values.get("mal_client_id", "")).strip(),
        mal_client_secret=os.environ.get(
            "MAL_CLIENT_SECRET", values.get("mal_client_secret", "")
        ).strip(),
        mal_redirect_uri=os.environ.get(
            "MAL_REDIRECT_URI",
            values.get("mal_redirect_uri", "http://localhost:8766/callback"),
        ).strip(),
        jellyfin_url=os.environ.get("JELLYFIN_URL", values.get("jellyfin_url", ""))
        .strip()
        .rstrip("/"),
        jellyfin_api_key=os.environ.get(
            "JELLYFIN_API_KEY", values.get("jellyfin_api_key", "")
        ).strip(),
        jellyfin_user=os.environ.get("JELLYFIN_USER", values.get("jellyfin_user", "")).strip(),
        jellyfin_libraries=library_names(
            os.environ.get("JELLYFIN_LIBRARIES", values.get("jellyfin_libraries", []))
        ),
    )
    return Config(
        **{
            name: ""
            if isinstance(value, str) and value.lower().startswith(PLACEHOLDER_PREFIXES)
            else value
            for name, value in config.__dict__.items()
        }
    )


def write_example_config(path: Path = CONFIG_PATH) -> None:
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "crunchyroll_browser": "auto",
                "mal_client_id": "your MAL API client ID",
                "mal_client_secret": "your MAL API client secret",
                "mal_redirect_uri": "http://localhost:8766/callback",
                "jellyfin_url": "optional; your Jellyfin server URL",
                "jellyfin_api_key": "optional; a Jellyfin API key",
                "jellyfin_user": "optional; your Jellyfin user name",
                "jellyfin_libraries": [],
            },
            indent=2,
        )
        + "\n"
    )
    path.chmod(0o600)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    path.chmod(0o600)
