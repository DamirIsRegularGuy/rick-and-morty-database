#!/usr/bin/env python3

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

BASE_URL = os.getenv(
    "SOURCE_API_URL",
    "https://rickandmortyapi.com/api"
).rstrip("/")

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_SHOW_ID = 60625

TMDB_TOKEN = os.getenv("TMDB_BEARER_TOKEN")

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data"

TIMEOUT = 30
MAX_RETRIES = 8
MAX_RETRY_DELAY_SECONDS = 120
PAGE_DELAY_SECONDS = 1.0

API_SESSION = requests.Session()
API_SESSION.headers.update({
    "User-Agent": "rick-and-morty-database-mirror/1.0",
    "Accept": "application/json",
})

TMDB_SESSION = requests.Session()
TMDB_SESSION.headers.update({
    "User-Agent": "rick-and-morty-database-mirror/1.0",
    "Accept": "application/json",
})

RESOURCES = {
    "character": "characters.json",
    "episode": "episodes.json",
    "location": "locations.json",
}


# ---------------------------------------------------------
# HTTP utilities
# ---------------------------------------------------------

def retry_delay(
    response: requests.Response | None,
    attempt: int
) -> float:
    """Calculate delay before retrying a failed request."""

    if response is not None:
        retry_after = response.headers.get("Retry-After")

        if retry_after:
            try:
                return min(
                    float(retry_after),
                    MAX_RETRY_DELAY_SECONDS
                )
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)

                    seconds = (
                        retry_at - datetime.now(timezone.utc)
                    ).total_seconds()

                    return min(
                        max(seconds, 1.0),
                        MAX_RETRY_DELAY_SECONDS
                    )

                except (
                    TypeError,
                    ValueError,
                    OverflowError
                ):
                    pass

    return min(
        2 ** (attempt + 1),
        MAX_RETRY_DELAY_SECONDS
    )


def get_json(
    url: str,
    session: requests.Session
) -> dict[str, Any]:
    """Download JSON with retries and rate-limit handling."""

    last_error = None

    for attempt in range(MAX_RETRIES + 1):
        response = None

        try:
            response = session.get(
                url,
                timeout=TIMEOUT
            )

            if response.status_code in (
                429, 500, 502, 503, 504
            ):
                if attempt >= MAX_RETRIES:
                    response.raise_for_status()

                wait_seconds = retry_delay(
                    response,
                    attempt
                )

                print(
                    f"HTTP {response.status_code}. "
                    f"Waiting {wait_seconds:.0f} seconds "
                    f"before retry {attempt + 1}/{MAX_RETRIES}...",
                    flush=True
                )

                time.sleep(wait_seconds)
                continue

            response.raise_for_status()

            payload = response.json()

            if not isinstance(payload, dict):
                raise ValueError(
                    f"Expected JSON object from {url}"
                )

            return payload

        except (
            requests.RequestException,
            ValueError
        ) as exc:

            last_error = exc

            if attempt >= MAX_RETRIES:
                break

            wait_seconds = retry_delay(
                response,
                attempt
            )

            print(
                f"Request failed: {exc}. "
                f"Waiting {wait_seconds:.0f} seconds "
                f"before retry {attempt + 1}/{MAX_RETRIES}...",
                flush=True
            )

            time.sleep(wait_seconds)

    raise RuntimeError(
        f"Could not download {url}: {last_error}"
    ) from last_error


# ---------------------------------------------------------
# Rick and Morty API
# ---------------------------------------------------------

def download_resource(
    resource: str
) -> list[dict[str, Any]]:
    """Download all pages of a Rick and Morty API resource."""

    url = f"{BASE_URL}/{resource}"

    records = []
    page_number = 0

    while url:
        page_number += 1

        print(
            f"Downloading {resource}, page {page_number}...",
            flush=True
        )

        payload = get_json(
            url,
            API_SESSION
        )

        page_records = payload.get("results", [])

        if not isinstance(page_records, list):
            raise ValueError(
                f"Unexpected results format for {resource}"
            )

        records.extend(page_records)

        info = payload.get("info") or {}
        url = info.get("next")

        if url:
            time.sleep(PAGE_DELAY_SECONDS)

    return records


# ---------------------------------------------------------
# TMDB
# ---------------------------------------------------------

def download_tmdb_episodes(
    old_episodes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Download all regular seasons from TMDB.

    Existing episodes are preserved to retain their original
    IDs, character links and creation dates.
    """

    if not TMDB_TOKEN:
        raise RuntimeError(
            "TMDB_BEARER_TOKEN environment variable is missing."
        )

    TMDB_SESSION.headers.update({
        "Authorization": f"Bearer {TMDB_TOKEN}"
    })

    show_url = (
        f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
    )

    print(
        "\nGetting TV show information from TMDB...",
        flush=True
    )

    show_data = get_json(
        show_url,
        TMDB_SESSION
    )

    seasons = show_data.get("seasons", [])

    if not isinstance(seasons, list) or not seasons:
        raise RuntimeError(
            "TMDB returned no seasons for the TV show."
        )

    # Index existing episodes by their SxxExx code.
    old_by_code = {}

    for episode in old_episodes:
        code = episode.get("episode")

        if code:
            old_by_code[code] = episode

    result = []
    seen_codes = set()

    regular_seasons = sorted(
        (
            season for season in seasons
            if int(season.get("season_number", 0)) > 0
        ),
        key=lambda season: int(season["season_number"])
    )

    for season in regular_seasons:
        season_number = int(season["season_number"])

        season_url = (
            f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
            f"/season/{season_number}"
        )

        print(
            f"Downloading TMDB season {season_number}...",
            flush=True
        )

        season_data = get_json(
            season_url,
            TMDB_SESSION
        )

        episodes = season_data.get("episodes", [])

        if not isinstance(episodes, list):
            raise ValueError(
                f"Unexpected episodes format "
                f"for season {season_number}"
            )

        for tmdb_episode in episodes:
            episode_number = int(
                tmdb_episode["episode_number"]
            )

            code = (
                f"S{season_number:02d}"
                f"E{episode_number:02d}"
            )

            # Avoid duplicate episode codes.
            if code in seen_codes:
                continue

            seen_codes.add(code)

            # Preserve the original Rick and Morty API data
            # whenever this episode already exists.
            old_episode = old_by_code.get(code)

            if old_episode is not None:
                result.append(old_episode)
                continue

            tmdb_id = tmdb_episode.get("id")

            if tmdb_id is None:
                raise ValueError(
                    f"TMDB episode {code} has no ID."
                )

            result.append({
                "id": int(tmdb_id),
                "name": tmdb_episode.get("name") or "",
                "air_date": tmdb_episode.get("air_date") or "",
                "episode": code,
                "characters": [],
                "url": (
                    f"https://www.themoviedb.org/tv/"
                    f"{TMDB_SHOW_ID}/season/{season_number}"
                    f"/episode/{episode_number}"
                ),
                "created": ""
            })

        time.sleep(PAGE_DELAY_SECONDS)

    if not result:
        raise RuntimeError(
            "TMDB returned zero episodes. "
            "Existing database will not be overwritten."
        )

    # Sort episodes by season and episode number.
    result.sort(
        key=lambda episode: (
            int(episode["episode"][1:3]),
            int(episode["episode"][4:6])
        )
    )

    return result


# ---------------------------------------------------------
# JSON utilities
# ---------------------------------------------------------

def write_json(
    path: Path,
    payload: Any
) -> None:
    """Safely write JSON to disk."""

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_path = path.with_suffix(
        path.suffix + ".tmp"
    )

    temporary_path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )

    temporary_path.replace(path)


# ---------------------------------------------------------
# Main
# ---------------------------------------------------------

def main() -> int:

    if not TMDB_TOKEN:
        raise RuntimeError(
            "TMDB_BEARER_TOKEN is not configured in GitHub Secrets."
        )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    downloaded = {}

    # Download characters, episodes and locations from
    # the original API before modifying any existing files.
    for resource, filename in RESOURCES.items():

        print(
            f"\nDownloading {resource}...",
            flush=True
        )

        records = download_resource(resource)

        destination = OUTPUT_DIR / filename

        if not records and destination.exists():
            raise RuntimeError(
                f"API returned zero {resource} records. "
                f"Keeping existing {destination}"
            )

        downloaded[resource] = records

        print(
            f"Received {len(records)} {resource} records.",
            flush=True
        )

    # Replace the old episode list with the combined
    # TMDB + original API dataset.
    downloaded["episode"] = download_tmdb_episodes(
        downloaded["episode"]
    )

    print(
        f"\nTotal episodes: {len(downloaded['episode'])}",
        flush=True
    )

    # Save all resources.
    for resource, filename in RESOURCES.items():

        write_json(
            OUTPUT_DIR / filename,
            {
                "info": {
                    "count": len(downloaded[resource])
                },
                "results": downloaded[resource]
            }
        )

    # Save database metadata.
    index = {
        "source": BASE_URL,
        "episodes_source": "TMDB",
        "tmdb_show_id": TMDB_SHOW_ID,
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds"),
        "counts": {
            resource: len(records)
            for resource, records in downloaded.items()
        },
        "files": RESOURCES
    }

    write_json(
        OUTPUT_DIR / "index.json",
        index
    )

    print(
        "\nDatabase updated successfully!",
        flush=True
    )

    print(
        f"Files saved to: {OUTPUT_DIR}",
        flush=True
    )

    return 0


if __name__ == "__main__":

    try:
        raise SystemExit(main())

    except Exception as error:

        print(
            f"ERROR: {error}",
            file=sys.stderr
        )

        raise SystemExit(1)
