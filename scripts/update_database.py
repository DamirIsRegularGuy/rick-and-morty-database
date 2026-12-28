
#!/usr/bin/env python3

from __future__ import annotations

import json
import os
import re
import sys
import time

from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests


# =========================================================
# CONFIGURATION
# =========================================================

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
    "User-Agent": "rick-andmorty-database-mirror/2.0",
    "Accept": "application/json",
})

TMDB_SESSION = requests.Session()
TMDB_SESSION.headers.update({
    "User-Agent": "rick-and-morty-database-mirror/2.0",
    "Accept": "application/json",
})

RESOURCES = {
    "character": "characters.json",
    "episode": "episodes.json",
    "location": "locations.json",
}


# =========================================================
# HTTP
# =========================================================

def retry_delay(
    response: requests.Response | None,
    attempt: int
) -> float:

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
                    f"Retry in {wait_seconds:.0f} seconds...",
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
                f"Retry in {wait_seconds:.0f} seconds...",
                flush=True
            )

            time.sleep(wait_seconds)

    raise RuntimeError(
        f"Could not download {url}: {last_error}"
    ) from last_error


# =========================================================
# ORIGINAL RICK AND MORTY API
# =========================================================

def download_resource(
    resource: str
) -> list[dict[str, Any]]:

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


# =========================================================
# CHARACTER MATCHING
# =========================================================

def normalize_name(value: str) -> str:
    """
    Normalize names for comparison.

    Examples:
        Rick Sanchez       -> ricksanchez
        Rick-Sanchez       -> ricksanchez
        Rick Sanchez (voice) -> ricksanchez
    """

    value = (value or "").casefold().strip()

    value = re.sub(
        r"\s*\((voice|uncredited|archive footage)\)\s*$",
        "",
        value
    )

    return re.sub(
        r"[^a-z0-9]",
        "",
        value
    )



def build_character_index(
    characters: list[dict[str, Any]]
) -> tuple[dict[str, int], dict[str, int]]:

    exact_index = {}
    normalized_names = {}

    for character in characters:
        name = character.get("name")
        character_id = character.get("id")

        if not name or character_id is None:
            continue

        character_id = int(character_id)
        normalized = normalize_name(name)

        if not normalized:
            continue

        # Если имена повторяются, выбираем персонажа
        # с наименьшим ID — основную запись.
        if (
            normalized not in exact_index
            or character_id < exact_index[normalized]
        ):
            exact_index[normalized] = character_id
            normalized_names[normalized] = character_id

    return exact_index, normalized_names

def find_character_id(
    name: str,
    exact_index: dict[str, int],
    normalized_names: dict[str, int]
) -> int | None:

    normalized = normalize_name(name)

    if not normalized:
        return None

    # First: exact normalized match.
    if normalized in exact_index:
        return exact_index[normalized]

    # Second: conservative fuzzy matching.
    # We accept only a very close and unambiguous match.

    candidates = []

    for known_name, character_id in normalized_names.items():

        score = SequenceMatcher(
            None,
            normalized,
            known_name
        ).ratio()

        if score >= 0.92:
            candidates.append((score, character_id))

    candidates.sort(
        key=lambda item: item[0],
        reverse=True
    )

    if not candidates:
        return None

    best_score, best_id = candidates[0]

    if len(candidates) > 1:
        second_score = candidates[1][0]

        # Avoid ambiguous matches.
        if best_score - second_score < 0.05:
            return None

    return best_id


def extract_id_from_url(url: str) -> int | None:

    if not isinstance(url, str):
        return None

    match = re.search(r"/(\d+)/?$", url)

    if not match:
        return None

    return int(match.group(1))


# =========================================================
# TMDB EPISODES AND CREDITS
# =========================================================

def download_tmdb_episodes(
    old_episodes: list[dict[str, Any]],
    characters: list[dict[str, Any]]
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]]
]:

    if not TMDB_TOKEN:
        raise RuntimeError(
            "TMDB_BEARER_TOKEN is missing."
        )

    TMDB_SESSION.headers.update({
        "Authorization": f"Bearer {TMDB_TOKEN}"
    })

    exact_index, normalized_names = build_character_index(
        characters
    )

    if not exact_index:
        raise RuntimeError(
            "Character database is empty."
        )

    show = get_json(
        f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}",
        TMDB_SESSION
    )

    seasons = show.get("seasons", [])

    old_by_code = {
        episode["episode"]: episode
        for episode in old_episodes
        if episode.get("episode")
    }

    result = []
    seen = set()

    total_matched = 0
    total_unmatched = 0

    for season in sorted(
        seasons,
        key=lambda item: int(item.get("season_number", 0))
    ):

        season_number = int(
            season.get("season_number", 0)
        )

        # Skip specials.
        if season_number <= 0:
            continue

        print(
            f"\nProcessing season {season_number}...",
            flush=True
        )

        season_data = get_json(
            f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
            f"/season/{season_number}",
            TMDB_SESSION
        )

        for ep in season_data.get("episodes", []):

            episode_number = int(ep["episode_number"])

            code = (
                f"S{season_number:02d}"
                f"E{episode_number:02d}"
            )

            if code in seen:
                continue

            seen.add(code)

            old = old_by_code.get(code)

            # -------------------------------------------------
            # IMPORTANT:
            # We DO NOT skip old episodes.
            # Credits are downloaded for every episode.
            # -------------------------------------------------

            credits = get_json(
                f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
                f"/season/{season_number}"
                f"/episode/{episode_number}/credits",
                TMDB_SESSION
            )

            matched_ids = set()

            # Keep all old character links.
            if old:
                for character_url in old.get("characters", []):
                    character_id = extract_id_from_url(
                        character_url
                    )

                    if character_id is not None:
                        matched_ids.add(character_id)

            unmatched_names = []

            cast = (
                credits.get("cast", []) +
                credits.get("guest_stars", [])
            )

            for person in cast:

                role_name = person.get("character", "")

                character_id = find_character_id(
                    role_name,
                    exact_index,
                    normalized_names
                )

                if character_id is not None:
                    matched_ids.add(character_id)
                elif role_name:
                    unmatched_names.append(role_name)

            character_urls = [
                f"{BASE_URL}/character/{character_id}"
                for character_id in sorted(matched_ids)
            ]

            if matched_ids:
                total_matched += 1
            else:
                total_unmatched += 1

            # -------------------------------------------------
            # Preserve the original ID for existing episodes.
            # Use TMDB ID only for new episodes.
            # -------------------------------------------------

            if old:
                episode_record = dict(old)
            else:
                tmdb_id = ep.get("id")

                if tmdb_id is None:
                    raise RuntimeError(
                        f"Missing TMDB ID for {code}"
                    )

                episode_record = {
                    "id": int(tmdb_id),
                    "name": "",
                    "air_date": "",
                    "episode": code,
                    "characters": [],
                    "url": "",
                    "created": ""
                }

            episode_record["name"] = (
                ep.get("name") or
                episode_record.get("name") or
                ""
            )

            episode_record["air_date"] = (
                ep.get("air_date") or
                episode_record.get("air_date") or
                ""
            )

            episode_record["episode"] = code

            # Merge old and newly matched characters.
            episode_record["characters"] = character_urls

            if not episode_record.get("url"):
                episode_record["url"] = (
                    f"https://www.themoviedb.org/tv/{TMDB_SHOW_ID}"
                    f"/season/{season_number}"
                    f"/episode/{episode_number}"
                )

            if not episode_record.get("created"):
                episode_record["created"] = ""

            result.append(episode_record)

            if unmatched_names:
                print(
                    f"  {code}: unmatched roles: "
                    f"{', '.join(sorted(set(unmatched_names))[:10])}",
                    flush=True
                )

            print(
                f"  {code}: {len(matched_ids)} characters",
                flush=True
            )

            time.sleep(0.25)

    if not result:
        raise RuntimeError(
            "TMDB returned zero episodes."
        )

    result.sort(
        key=lambda episode: (
            int(episode["episode"][1:3]),
            int(episode["episode"][4:6])
        )
    )

    print("\nTMDB processing results:")
    print(f"Episodes with characters: {total_matched}")
    print(f"Episodes without matches: {total_unmatched}")
    print(f"Total episodes: {len(result)}")

    # ---------------------------------------------------------
    # Update reverse links:
    # characters.json -> character.episode
    # ---------------------------------------------------------

    updated_characters = update_character_episode_links(
        characters,
        result
    )

    return result, updated_characters


# =========================================================
# REVERSE RELATIONSHIPS
# =========================================================

def update_character_episode_links(
    characters: list[dict[str, Any]],
    episodes: list[dict[str, Any]]
) -> list[dict[str, Any]]:

    print(
        "\nUpdating character -> episode relationships...",
        flush=True
    )

    character_map = {
        int(character["id"]): character
        for character in characters
        if character.get("id") is not None
    }

    # Start with existing links.
    episode_links = {}

    for character_id, character in character_map.items():

        existing = character.get("episode", [])

        if not isinstance(existing, list):
            existing = []

        episode_links[character_id] = set(existing)

    # Add links from every episode.
    for episode in episodes:

        episode_id = episode.get("id")

        if episode_id is None:
            continue

        episode_url = (
            f"{BASE_URL}/episode/{int(episode_id)}"
        )

        for character_url in episode.get("characters", []):

            character_id = extract_id_from_url(
                character_url
            )

            if character_id not in character_map:
                continue

            episode_links[character_id].add(
                episode_url
            )

    # Write updated links back to characters.
    updated_count = 0

    for character_id, character in character_map.items():

        old_links = character.get("episode", [])

        new_links = sorted(
            episode_links[character_id],
            key=lambda url: (
                extract_id_from_url(url) or 0
            )
        )

        if set(old_links) != set(new_links):
            updated_count += 1

        character["episode"] = new_links

    print(
        f"Updated episode links for {updated_count} characters.",
        flush=True
    )

    return characters


# =========================================================
# JSON
# =========================================================

def write_json(
    path: Path,
    payload: Any
) -> None:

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


# =========================================================
# MAIN
# =========================================================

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

    # ---------------------------------------------------------
    # Download original API resources.
    # ---------------------------------------------------------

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

    # ---------------------------------------------------------
    # Download TMDB episodes and update both directions
    # of character/episode relationships.
    # ---------------------------------------------------------

    (
        downloaded["episode"],
        downloaded["character"]
    ) = download_tmdb_episodes(
        downloaded["episode"],
        downloaded["character"]
    )

    print("\nFinal database counts:")

    for resource, records in downloaded.items():
        print(f"{resource}: {len(records)}")

    # ---------------------------------------------------------
    # Save resources.
    # ---------------------------------------------------------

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

    # ---------------------------------------------------------
    # Save index.
    # ---------------------------------------------------------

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
            f"\nERROR: {error}",
            file=sys.stderr
        )

        raise SystemExit(1)
