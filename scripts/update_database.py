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


def normalize_character_name(value: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


def download_tmdb_episodes(
    old_episodes: list[dict[str, Any]],
    characters: list[dict[str, Any]]
) -> list[dict[str, Any]]:

    if not TMDB_TOKEN:
        raise RuntimeError("TMDB_BEARER_TOKEN is missing.")

    TMDB_SESSION.headers.update({
        "Authorization": f"Bearer {TMDB_TOKEN}"
    })

    character_ids = {
        normalize_character_name(c["name"]): int(c["id"])
        for c in characters
        if c.get("name") and c.get("id") is not None
    }

    if not character_ids:
        raise RuntimeError("Character database is empty.")

    show = get_json(
        f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}",
        TMDB_SESSION
    )

    seasons = show.get("seasons", [])

    old_by_code = {
        e["episode"]: e
        for e in old_episodes
        if e.get("episode")
    }

    result = []
    seen = set()

    for season in sorted(
        seasons,
        key=lambda s: int(s.get("season_number", 0))
    ):
        season_number = int(season.get("season_number", 0))

        if season_number <= 0:
            continue

        season_data = get_json(
            f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}/season/{season_number}",
            TMDB_SESSION
        )

        for ep in season_data.get("episodes", []):
            episode_number = int(ep["episode_number"])
            code = f"S{season_number:02d}E{episode_number:02d}"

            if code in seen:
                continue
            seen.add(code)

            old = old_by_code.get(code)

            # Сохраняем старые эпизоды с их оригинальными персонажами.
            if old and old.get("characters"):
                result.append(old)
                continue

            credits = get_json(
                f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
                f"/season/{season_number}/episode/{episode_number}/credits",
                TMDB_SESSION
            )

            matched = []
            used = set()

            for person in (
                credits.get("cast", []) +
                credits.get("guest_stars", [])
            ):
                name = normalize_character_name(
                    person.get("character", "")
                )

                character_id = character_ids.get(name)

                if character_id and character_id not in used:
                    used.add(character_id)
                    matched.append(character_id)

            if not matched:
                print(f"WARNING: No characters matched for {code}")

            tmdb_id = ep.get("id")

            if tmdb_id is None:
                raise RuntimeError(f"Missing TMDB ID for {code}")

            result.append({
                "id": int(tmdb_id),
                "name": ep.get("name") or "",
                "air_date": ep.get("air_date") or "",
                "episode": code,
                "characters": [
                    f"https://rickandmortyapi.com/api/character/{cid}"
                    for cid in matched
                ],
                "url": (
                    f"https://www.themoviedb.org/tv/{TMDB_SHOW_ID}"
                    f"/season/{season_number}/episode/{episode_number}"
                ),
                "created": ""
            })

            time.sleep(0.25)

    if not result:
        raise RuntimeError("TMDB returned zero episodes.")

    result.sort(key=lambda e: (
        int(e["episode"][1:3]),
        int(e["episode"][4:6])
    ))

    with_characters = sum(
        bool(e.get("characters")) for e in result
    )

    print(
        f"Characters matched: {with_characters}/{len(result)} episodes."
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
        downloaded["episode"],
        downloaded["character"]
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
