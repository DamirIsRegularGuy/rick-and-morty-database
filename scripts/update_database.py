
#!/usr/bin/env python3

from __future__ import annotations

import json
import os
import re
import sys
import time
import zlib

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from typing import Any

import requests


# =========================================================
# CONFIGURATION#!/usr/bin/env python3

from __future__ import annotations

import json
import os
import re
import sys
import time
import zlib

from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote
from typing import Any

import requests


# =========================================================
# CONFIGURATION
# =========================================================

BASE_URL = "https://rickandmortyapi.com/api"

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_SHOW_ID = 60625
TMDB_TOKEN = os.getenv("TMDB_BEARER_TOKEN")

FANDOM_API = "https://rickandmorty.fandom.com/api.php"

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data"

TIMEOUT = 30
MAX_RETRIES = 6

RESOURCES = {
    "character": "characters.json",
    "episode": "episodes.json",
    "location": "locations.json",
}

API_SESSION = requests.Session()
API_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

TMDB_SESSION = requests.Session()
TMDB_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

FANDOM_SESSION = requests.Session()
FANDOM_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

FANDOM_CACHE = {}

GENERATED_SOURCE = "TMDB + Rick and Morty Wiki"

MONTHS = (
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
)


# =========================================================
# HTTP
# =========================================================

def get_json(
    url: str,
    session: requests.Session,
    params: dict | None = None
) -> dict:

    last_error = None

    for attempt in range(MAX_RETRIES):

        try:
            response = session.get(
                url,
                params=params,
                timeout=TIMEOUT
            )

            if response.status_code == 429:
                wait = int(
                    response.headers.get("Retry-After", 10)
                )
                time.sleep(min(wait, 120))
                continue

            if response.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError("Invalid JSON response")

            return data

        except (
            requests.RequestException,
            ValueError
        ) as error:

            last_error = error

            if attempt + 1 < MAX_RETRIES:
                time.sleep(2 ** attempt)

    raise RuntimeError(
        f"Request failed: {url}: {last_error}"
    )


# =========================================================
# ORIGINAL API
# =========================================================

def download_resource(resource: str) -> list[dict]:

    url = f"{BASE_URL}/{resource}"
    records = []

    while url:

        print(f"Downloading {resource}: {url}")

        payload = get_json(
            url,
            API_SESSION
        )

        records.extend(
            payload.get("results", [])
        )

        url = (payload.get("info") or {}).get("next")

        time.sleep(0.5)

    return records


def read_existing_characters() -> list[dict]:

    path = OUTPUT_DIR / "characters.json"

    if not path.exists():
        return []

    try:
        data = json.loads(
            path.read_text(encoding="utf-8")
        )

        return data.get("results", [])

    except Exception as error:

        print(
            f"WARNING: Could not read old characters: {error}"
        )

        return []


# =========================================================
# CHARACTER NAMES
# =========================================================

def normalize_name(value: str) -> str:

    value = (value or "").casefold().strip()

    return re.sub(
        r"[^a-z0-9]",
        "",
        value
    )


# Роли, которые не являются персонажами.
IGNORED_ROLES = {
    "", "voice", "additionalvoices", "various", "uncredited",
    "archivefootage", "unknown", "himself", "herself", "themselves",
    "self", "man", "woman", "child", "doctor",
}


def clean_role_name(value: str) -> str:
    """'Rick Sanchez (voice) (uncredited)' -> 'Rick Sanchez'."""
    value = re.sub(r"\([^()]*\)", "", value or "")
    return " ".join(value.split())


def build_character_index(
    characters: list[dict]
) -> dict[str, int]:

    index = {}

    # IMPORTANT:
    # Sort by ID and keep the first occurrence.
    # This prevents alternate Ricks/Mortys from
    # replacing the main character records.

    for character in sorted(
        characters,
        key=lambda c: int(c.get("id", 0))
    ):

        name = character.get("name")
        character_id = character.get("id")

        if not name or character_id is None:
            continue

        normalized = normalize_name(name)

        if normalized and normalized not in index:
            index[normalized] = int(character_id)

    return index


def find_character_id(
    name: str,
    index: dict[str, int]
) -> int | None:

    return index.get(
        normalize_name(name)
    )


# =========================================================
# FANDOM WIKI
# =========================================================

def get_fandom_data(name: str) -> dict | None:

    normalized = normalize_name(name)

    if not normalized:
        return None

    if normalized in FANDOM_CACHE:
        return FANDOM_CACHE[normalized]

    result = None

    try:

        search = FANDOM_SESSION.get(
            FANDOM_API,
            params={
                "action": "query",
                "list": "search",
                "srsearch": name,
                "srlimit": 5,
                "format": "json"
            },
            timeout=15
        )

        search.raise_for_status()

        search_data = search.json()

        candidates = (
            search_data.get("query", {})
            .get("search", [])
        )

        # Only accept an exact title match.
        page_title = None

        for candidate in candidates:

            title = candidate.get("title", "")

            if normalize_name(title) == normalized:
                page_title = title
                break

        if page_title:

            page_data = get_json(
                FANDOM_API,
                FANDOM_SESSION,
                {
                    "action": "query",
                    "titles": page_title,
                    "prop": "pageimages",
                    "piprop": "original",
                    "format": "json"
                }
            )

            pages = (
                page_data.get("query", {})
                .get("pages", {})
            )

            page = next(
                iter(pages.values()),
                {}
            )

            image = (
                page.get("original", {})
                .get("source", "")
            )

            page_url = (
                "https://rickandmorty.fandom.com/wiki/"
                + quote(page_title.replace(" ", "_"))
            )

            result = {
                "image": image,
                "url": page_url
            }

    except Exception as error:

        print(
            f"  Wiki lookup failed for {name}: {error}"
        )

    FANDOM_CACHE[normalized] = result

    time.sleep(0.2)

    return result


# =========================================================
# NEW CHARACTERS
# =========================================================

def generate_character_id(
    name: str,
    existing_ids: set[int]
) -> int:

    normalized = normalize_name(name)

    # Stable ID in a reserved range.
    # It does not depend on the order of API results.

    character_id = (
        1_000_000_000
        + zlib.crc32(normalized.encode("utf-8"))
        % 1_000_000_000
    )

    while character_id in existing_ids:
        character_id += 1

    return character_id


def create_new_character(
    name: str,
    characters: list[dict],
    index: dict[str, int],
    old_generated: dict[str, dict]
) -> int | None:

    normalized = normalize_name(name)

    if not normalized:
        return None

    # Character already exists?
    existing_id = index.get(normalized)

    if existing_id is not None:
        return existing_id

    existing_ids = {
        int(c["id"])
        for c in characters
        if c.get("id") is not None
    }

    character_id = generate_character_id(
        name,
        existing_ids
    )

    print(
        f"  NEW CHARACTER: {name} (ID {character_id})",
        flush=True
    )

    # Try to find a character image and Wiki page.
    # Картинку и дату берём из прошлого запуска, если они уже есть.
    old = old_generated.get(normalized, {})
    image = old.get("image", "")
    external_url = old.get("external_url", "")

    if not image:
        wiki = get_fandom_data(name) or {}
        image = wiki.get("image", "")
        external_url = wiki.get("url", "") or external_url

    character = {
        "id": character_id,
        "name": name,
        "status": "unknown",
        "species": "unknown",
        "type": "",
        "gender": "unknown",

        "origin": {
            "name": "unknown",
            "url": ""
        },

        "location": {
            "name": "unknown",
            "url": ""
        },

        "image": image,
        "episode": [],

        "url": (
            external_url
            or f"https://www.themoviedb.org/tv/{TMDB_SHOW_ID}"
        ),

        "created": old.get("created") or datetime.now(
            timezone.utc
        ).isoformat(timespec="milliseconds"),

        "data_source": GENERATED_SOURCE,
        "external_url": external_url
    }

    characters.append(character)

    index[normalized] = character_id

    return character_id


# =========================================================
# TMDB
# =========================================================

def split_role_names(value: str) -> list[str]:
    names = []
    # Сначала убираем скобки (внутри них тоже может быть "/").
    for part in clean_role_name(value).split("/"):
        name = part.strip()
        if normalize_name(name) not in IGNORED_ROLES:
            names.append(name)
    return names


def format_air_date(value: str) -> str:
    """'2022-09-04' -> 'September 4, 2022', как в оригинальном API."""
    day = date.fromisoformat(value)
    return f"{MONTHS[day.month - 1]} {day.day}, {day.year}"


def add_tmdb_episodes(
    api_episodes: list[dict],
    characters: list[dict],
    old_characters: list[dict]
) -> list[dict]:
    """
    Эпизоды из оригинального API не меняются.
    Из TMDB добавляются только вышедшие эпизоды, которых там нет.
    Список characters дополняется новыми персонажами.
    """

    TMDB_SESSION.headers["Authorization"] = f"Bearer {TMDB_TOKEN}"

    index = build_character_index(characters)

    old_generated = {
        normalize_name(clean_role_name(c.get("name", ""))): c
        for c in old_characters
        if c.get("data_source") == GENERATED_SOURCE
    }

    result = list(api_episodes)
    known = {e["episode"] for e in api_episodes}
    today = datetime.now(timezone.utc).date().isoformat()
    show_url = f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"

    show = get_json(show_url, TMDB_SESSION)

    for season in show.get("seasons", []):
        season_number = int(season.get("season_number", 0))

        if season_number <= 0:
            continue

        season_data = get_json(
            f"{show_url}/season/{season_number}",
            TMDB_SESSION
        )

        for ep in season_data.get("episodes", []):
            number = int(ep["episode_number"])
            code = f"S{season_number:02d}E{number:02d}"
            air_date = ep.get("air_date") or ""

            # Уже есть в API, ещё не вышел или дата неизвестна.
            if code in known or not air_date or air_date > today:
                continue

            known.add(code)

            credits = get_json(
                f"{show_url}/season/{season_number}"
                f"/episode/{number}/credits",
                TMDB_SESSION
            )

            ids = set()

            for person in (
                credits.get("cast", [])
                + credits.get("guest_stars", [])
            ):
                for name in split_role_names(person.get("character", "")):
                    character_id = create_new_character(
                        name, characters, index, old_generated
                    )
                    if character_id is not None:
                        ids.add(character_id)

            result.append({
                "id": int(ep["id"]),
                "name": ep.get("name") or "",
                "air_date": format_air_date(air_date),
                "episode": code,
                "characters": [
                    f"{BASE_URL}/character/{cid}" for cid in sorted(ids)
                ],
                "url": (
                    f"https://www.themoviedb.org/tv/{TMDB_SHOW_ID}"
                    f"/season/{season_number}/episode/{number}"
                ),
                "created": f"{air_date}T00:00:00.000Z",
            })

            print(f"  {code}: {len(ids)} characters")
            time.sleep(0.2)

    result.sort(key=lambda e: e["episode"])

    return result


# =========================================================
# CHARACTER <-> EPISODE LINKS
# =========================================================

def update_character_episode_links(
    characters: list[dict],
    episodes: list[dict]
) -> list[dict]:

    print(
        "\nUpdating character episode links..."
    )

    character_map = {
        int(c["id"]): c
        for c in characters
        if c.get("id") is not None
    }

    episode_links = {}

    for character_id, character in character_map.items():

        # Generated character links are rebuilt
        # completely on every run.

        if character.get("data_source") == GENERATED_SOURCE:

            episode_links[character_id] = set()

        else:

            episode_links[character_id] = set(
                character.get("episode", [])
            )

    for episode in episodes:

        episode_id = episode.get("id")

        if episode_id is None:
            continue

        episode_url = (
            f"{BASE_URL}/episode/{int(episode_id)}"
        )

        for character_url in episode.get(
            "characters", []
        ):

            match = re.search(
                r"/(\d+)/?$",
                character_url
            )

            if not match:
                continue

            character_id = int(match.group(1))

            if character_id not in character_map:
                continue

            episode_links[character_id].add(
                episode_url
            )

    updated = 0

    for character_id, character in character_map.items():

        new_links = sorted(
            episode_links[character_id],
            key=lambda url: (
                int(re.search(r"/(\d+)/?$", url).group(1))
            )
        )

        old_links = character.get("episode", [])

        if set(old_links) != set(new_links):
            updated += 1

        character["episode"] = new_links

    print(
        f"Updated {updated} character records."
    )

    return characters


# =========================================================
# SAVE JSON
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
            "TMDB_BEARER_TOKEN is not configured."
        )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # Read old generated characters BEFORE downloading
    # the fresh original API database.

    old_characters = read_existing_characters()

    downloaded = {}

    for resource, filename in RESOURCES.items():

        print(
            f"\nDownloading {resource}..."
        )

        records = download_resource(resource)

        if not records:
            raise RuntimeError(
                f"Empty response for {resource}"
            )

        downloaded[resource] = records

        print(
            f"Downloaded {len(records)} {resource} records."
        )

    # Добавляем из TMDB то, чего нет в API.
    # Персонажи из TMDB каждый раз строятся заново,
    # поэтому старые дубликаты "(voice)" исчезнут сами.
    downloaded["episode"] = add_tmdb_episodes(
        downloaded["episode"],
        downloaded["character"],
        old_characters
    )

    # Update reverse relationships.
    downloaded["character"] = update_character_episode_links(
        downloaded["character"],
        downloaded["episode"]
    )

    # Save all resources.
    for resource, filename in RESOURCES.items():

        records = downloaded[resource]

        write_json(
            OUTPUT_DIR / filename,
            {
                "info": {
                    "count": len(records)
                },
                "results": records
            }
        )

    # Database index.
    index = {
        "source": BASE_URL,
        "episodes_source": "TMDB",
        "new_characters_source": [
            "TMDB episode credits",
            "Rick and Morty Wiki"
        ],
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

    print("\n================================")
    print("DATABASE UPDATED SUCCESSFULLY")
    print("================================")

    for resource, records in downloaded.items():
        print(f"{resource}: {len(records)}")

    # Check main characters.
    for name in (
        "Rick Sanchez",
        "Morty Smith"
    ):

        character = next(
            (
                c for c in downloaded["character"]
                if c.get("name") == name
                and int(c.get("id", 0)) < 1_000_000_000
                and int(c.get("id", 0)) <= 5
            ),
            None
        )

        if character:
            print(
                f"{name}: {len(character.get('episode', []))} episodes"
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
# =========================================================

BASE_URL = "https://rickandmortyapi.com/api"

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_SHOW_ID = 60625
TMDB_TOKEN = os.getenv("TMDB_BEARER_TOKEN")

FANDOM_API = "https://rickandmorty.fandom.com/api.php"

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data"

TIMEOUT = 30
MAX_RETRIES = 6

RESOURCES = {
    "character": "characters.json",
    "episode": "episodes.json",
    "location": "locations.json",
}

API_SESSION = requests.Session()
API_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

TMDB_SESSION = requests.Session()
TMDB_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

FANDOM_SESSION = requests.Session()
FANDOM_SESSION.headers.update({
    "User-Agent": "RickMortyDatabase/3.0",
    "Accept": "application/json",
})

FANDOM_CACHE = {}


# =========================================================
# HTTP
# =========================================================

def get_json(
    url: str,
    session: requests.Session,
    params: dict | None = None
) -> dict:

    last_error = None

    for attempt in range(MAX_RETRIES):

        try:
            response = session.get(
                url,
                params=params,
                timeout=TIMEOUT
            )

            if response.status_code == 429:
                wait = int(
                    response.headers.get("Retry-After", 10)
                )
                time.sleep(min(wait, 120))
                continue

            if response.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError("Invalid JSON response")

            return data

        except (
            requests.RequestException,
            ValueError
        ) as error:

            last_error = error

            if attempt + 1 < MAX_RETRIES:
                time.sleep(2 ** attempt)

    raise RuntimeError(
        f"Request failed: {url}: {last_error}"
    )


# =========================================================
# ORIGINAL API
# =========================================================

def download_resource(resource: str) -> list[dict]:

    url = f"{BASE_URL}/{resource}"
    records = []

    while url:

        print(f"Downloading {resource}: {url}")

        payload = get_json(
            url,
            API_SESSION
        )

        records.extend(
            payload.get("results", [])
        )

        url = (payload.get("info") or {}).get("next")

        time.sleep(0.5)

    return records


def read_existing_characters() -> list[dict]:

    path = OUTPUT_DIR / "characters.json"

    if not path.exists():
        return []

    try:
        data = json.loads(
            path.read_text(encoding="utf-8")
        )

        return data.get("results", [])

    except Exception as error:

        print(
            f"WARNING: Could not read old characters: {error}"
        )

        return []


# =========================================================
# CHARACTER NAMES
# =========================================================

def normalize_name(value: str) -> str:

    value = (value or "").casefold().strip()

    return re.sub(
        r"[^a-z0-9]",
        "",
        value
    )


# Explicit aliases for the main characters.
ALIASES = {
    "Rick Sanchez C-137": "Rick Sanchez",
    "Morty Smith Prime": "Morty Smith",
    "Summer Smith C-131": "Summer Smith",
    "Beth Smith C-131": "Beth Smith",
    "Jerry Smith 5126": "Jerry Smith",
}


def build_character_index(
    characters: list[dict]
) -> dict[str, int]:

    index = {}

    # IMPORTANT:
    # Sort by ID and keep the first occurrence.
    # This prevents alternate Ricks/Mortys from
    # replacing the main character records.

    for character in sorted(
        characters,
        key=lambda c: int(c.get("id", 0))
    ):

        name = character.get("name")
        character_id = character.get("id")

        if not name or character_id is None:
            continue

        normalized = normalize_name(name)

        if normalized and normalized not in index:
            index[normalized] = int(character_id)

    for alias, original in ALIASES.items():

        alias_key = normalize_name(alias)
        original_key = normalize_name(original)

        if original_key in index:
            index[alias_key] = index[original_key]

    return index


def find_character_id(
    name: str,
    index: dict[str, int]
) -> int | None:

    return index.get(
        normalize_name(name)
    )


# =========================================================
# FANDOM WIKI
# =========================================================

def get_fandom_data(name: str) -> dict | None:

    normalized = normalize_name(name)

    if not normalized:
        return None

    if normalized in FANDOM_CACHE:
        return FANDOM_CACHE[normalized]

    result = None

    try:

        search = FANDOM_SESSION.get(
            FANDOM_API,
            params={
                "action": "query",
                "list": "search",
                "srsearch": name,
                "srlimit": 5,
                "format": "json"
            },
            timeout=15
        )

        search.raise_for_status()

        search_data = search.json()

        candidates = (
            search_data.get("query", {})
            .get("search", [])
        )

        # Only accept an exact title match.
        page_title = None

        for candidate in candidates:

            title = candidate.get("title", "")

            if normalize_name(title) == normalized:
                page_title = title
                break

        if page_title:

            page_data = get_json(
                FANDOM_API,
                FANDOM_SESSION,
                {
                    "action": "query",
                    "titles": page_title,
                    "prop": "pageimages",
                    "piprop": "original",
                    "format": "json"
                }
            )

            pages = (
                page_data.get("query", {})
                .get("pages", {})
            )

            page = next(
                iter(pages.values()),
                {}
            )

            image = (
                page.get("original", {})
                .get("source", "")
            )

            page_url = (
                "https://rickandmorty.fandom.com/wiki/"
                + quote(page_title.replace(" ", "_"))
            )

            result = {
                "image": image,
                "url": page_url
            }

    except Exception as error:

        print(
            f"  Wiki lookup failed for {name}: {error}"
        )

    FANDOM_CACHE[normalized] = result

    time.sleep(0.2)

    return result


# =========================================================
# NEW CHARACTERS
# =========================================================

def generate_character_id(
    name: str,
    existing_ids: set[int]
) -> int:

    normalized = normalize_name(name)

    # Stable ID in a reserved range.
    # It does not depend on the order of API results.

    character_id = (
        1_000_000_000
        + zlib.crc32(normalized.encode("utf-8"))
        % 1_000_000_000
    )

    while character_id in existing_ids:
        character_id += 1

    return character_id


def create_new_character(
    name: str,
    characters: list[dict],
    index: dict[str, int]
) -> int | None:

    normalized = normalize_name(name)

    if not normalized:
        return None

    # Character already exists?
    existing_id = index.get(normalized)

    if existing_id is not None:
        return existing_id

    # Do not create generic cast entries.
    ignored = {
        "additionalvoices",
        "various",
        "uncredited",
        "archivefootage",
        "unknown",
        "himself",
        "herself",
        "themselves",
        "self",
    }

    if normalized in ignored:
        return None

    existing_ids = {
        int(c["id"])
        for c in characters
        if c.get("id") is not None
    }

    character_id = generate_character_id(
        name,
        existing_ids
    )

    print(
        f"  NEW CHARACTER: {name} (ID {character_id})",
        flush=True
    )

    # Try to find a character image and Wiki page.
    wiki = get_fandom_data(name) or {}

    image = wiki.get("image", "")
    external_url = wiki.get("url", "")

    character = {
        "id": character_id,
        "name": name,
        "status": "unknown",
        "species": "unknown",
        "type": "",
        "gender": "unknown",

        "origin": {
            "name": "unknown",
            "url": ""
        },

        "location": {
            "name": "unknown",
            "url": ""
        },

        "image": image,
        "episode": [],

        "url": (
            external_url
            or f"https://www.themoviedb.org/tv/{TMDB_SHOW_ID}"
        ),

        "created": datetime.now(
            timezone.utc
        ).isoformat(timespec="milliseconds"),

        "data_source": "TMDB + Rick and Morty Wiki",
        "external_url": external_url
    }

    characters.append(character)

    index[normalized] = character_id

    return character_id


def preserve_generated_characters(
    fresh_characters: list[dict],
    old_characters: list[dict]
) -> list[dict]:

    fresh_ids = {
        int(c["id"])
        for c in fresh_characters
        if c.get("id") is not None
    }

    fresh_names = {
        normalize_name(c.get("name", ""))
        for c in fresh_characters
    }

    preserved = 0

    for character in old_characters:

        if character.get("data_source") != (
            "TMDB + Rick and Morty Wiki"
        ):
            continue

        character_id = int(character["id"])
        normalized = normalize_name(
            character.get("name", "")
        )

        if character_id in fresh_ids:
            continue

        if normalized in fresh_names:
            continue

        # Links are rebuilt from the current episode list.
        character["episode"] = []

        fresh_characters.append(character)

        fresh_ids.add(character_id)
        fresh_names.add(normalized)

        preserved += 1

    print(
        f"Preserved generated characters: {preserved}"
    )

    return fresh_characters


# =========================================================
# TMDB
# =========================================================

def split_role_names(value: str) -> list[str]:

    if not value:
        return []

    # Some actors have multiple roles separated by slash.
    parts = re.split(r"\s*/\s*", value)

    return [
        part.strip()
        for part in parts
        if part.strip()
    ]


def download_tmdb_episodes(
    old_episodes: list[dict],
    characters: list[dict]
) -> tuple[list[dict], list[dict]]:

    if not TMDB_TOKEN:
        raise RuntimeError(
            "TMDB_BEARER_TOKEN is missing."
        )

    TMDB_SESSION.headers.update({
        "Authorization": f"Bearer {TMDB_TOKEN}"
    })

    character_index = build_character_index(
        characters
    )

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

    total_new_characters = 0
    total_matched = 0

    for season in sorted(
        seasons,
        key=lambda s: int(s.get("season_number", 0))
    ):

        season_number = int(
            season.get("season_number", 0)
        )

        if season_number <= 0:
            continue

        print(
            f"\nProcessing season {season_number}..."
        )

        season_data = get_json(
            f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
            f"/season/{season_number}",
            TMDB_SESSION
        )

        for ep in season_data.get("episodes", []):

            episode_number = int(
                ep["episode_number"]
            )

            code = (
                f"S{season_number:02d}"
                f"E{episode_number:02d}"
            )

            if code in seen:
                continue

            seen.add(code)

            old = old_by_code.get(code)

            # Download credits for EVERY episode,
            # including old episodes.

            credits = get_json(
                f"{TMDB_BASE_URL}/tv/{TMDB_SHOW_ID}"
                f"/season/{season_number}"
                f"/episode/{episode_number}/credits",
                TMDB_SESSION
            )

            matched_ids = set()

            # Preserve original character links.
            if old:

                for character_url in old.get(
                    "characters", []
                ):

                    match = re.search(
                        r"/(\d+)/?$",
                        character_url
                    )

                    if match:
                        matched_ids.add(
                            int(match.group(1))
                        )

            cast = (
                credits.get("cast", [])
                + credits.get("guest_stars", [])
            )

            for person in cast:

                role = person.get("character", "")

                for role_name in split_role_names(role):

                    character_id = find_character_id(
                        role_name,
                        character_index
                    )

                    if character_id is None:

                        # The original API only covers
                        # the first five seasons.
                        # Add new records from later seasons.

                        if season_number >= 6:

                            before = len(characters)

                            character_id = create_new_character(
                                role_name,
                                characters,
                                character_index
                            )

                            if len(characters) > before:
                                total_new_characters += 1

                    if character_id is not None:
                        matched_ids.add(character_id)

            if matched_ids:
                total_matched += 1

            character_urls = [
                f"{BASE_URL}/character/{cid}"
                for cid in sorted(matched_ids)
            ]

            # Keep original episode IDs for S01-S05.
            # Use TMDB IDs for new episodes.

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
                ep.get("name")
                or episode_record.get("name")
                or ""
            )

            episode_record["air_date"] = (
                ep.get("air_date")
                or episode_record.get("air_date")
                or ""
            )

            episode_record["episode"] = code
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

            print(
                f"  {code}: {len(matched_ids)} characters"
            )

            time.sleep(0.2)

    if not result:
        raise RuntimeError(
            "TMDB returned zero episodes."
        )

    result.sort(
        key=lambda e: (
            int(e["episode"][1:3]),
            int(e["episode"][4:6])
        )
    )

    print("\nTMDB RESULTS")
    print(f"Episodes: {len(result)}")
    print(f"Episodes with characters: {total_matched}")
    print(f"New characters added: {total_new_characters}")

    return result, characters


# =========================================================
# CHARACTER <-> EPISODE LINKS
# =========================================================

def update_character_episode_links(
    characters: list[dict],
    episodes: list[dict]
) -> list[dict]:

    print(
        "\nUpdating character episode links..."
    )

    character_map = {
        int(c["id"]): c
        for c in characters
        if c.get("id") is not None
    }

    episode_links = {}

    for character_id, character in character_map.items():

        # Generated character links are rebuilt
        # completely on every run.

        if character.get("data_source") == (
            "TMDB + Rick and Morty Wiki"
        ):

            episode_links[character_id] = set()

        else:

            episode_links[character_id] = set(
                character.get("episode", [])
            )

    for episode in episodes:

        episode_id = episode.get("id")

        if episode_id is None:
            continue

        episode_url = (
            f"{BASE_URL}/episode/{int(episode_id)}"
        )

        for character_url in episode.get(
            "characters", []
        ):

            match = re.search(
                r"/(\d+)/?$",
                character_url
            )

            if not match:
                continue

            character_id = int(match.group(1))

            if character_id not in character_map:
                continue

            episode_links[character_id].add(
                episode_url
            )

    updated = 0

    for character_id, character in character_map.items():

        new_links = sorted(
            episode_links[character_id],
            key=lambda url: (
                int(re.search(r"/(\d+)/?$", url).group(1))
            )
        )

        old_links = character.get("episode", [])

        if set(old_links) != set(new_links):
            updated += 1

        character["episode"] = new_links

    print(
        f"Updated {updated} character records."
    )

    return characters


# =========================================================
# SAVE JSON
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
            "TMDB_BEARER_TOKEN is not configured."
        )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # Read old generated characters BEFORE downloading
    # the fresh original API database.

    old_characters = read_existing_characters()

    downloaded = {}

    for resource, filename in RESOURCES.items():

        print(
            f"\nDownloading {resource}..."
        )

        records = download_resource(resource)

        if not records:
            raise RuntimeError(
                f"Empty response for {resource}"
            )

        downloaded[resource] = records

        print(
            f"Downloaded {len(records)} {resource} records."
        )

    # Preserve previously generated characters.
    downloaded["character"] = preserve_generated_characters(
        downloaded["character"],
        old_characters
    )

    # Download TMDB episodes and add new characters.
    (
        downloaded["episode"],
        downloaded["character"]
    ) = download_tmdb_episodes(
        downloaded["episode"],
        downloaded["character"]
    )

    # Update reverse relationships.
    downloaded["character"] = update_character_episode_links(
        downloaded["character"],
        downloaded["episode"]
    )

    # Save all resources.
    for resource, filename in RESOURCES.items():

        records = downloaded[resource]

        write_json(
            OUTPUT_DIR / filename,
            {
                "info": {
                    "count": len(records)
                },
                "results": records
            }
        )

    # Database index.
    index = {
        "source": BASE_URL,
        "episodes_source": "TMDB",
        "new_characters_source": [
            "TMDB episode credits",
            "Rick and Morty Wiki"
        ],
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

    print("\n================================")
    print("DATABASE UPDATED SUCCESSFULLY")
    print("================================")

    for resource, records in downloaded.items():
        print(f"{resource}: {len(records)}")

    # Check main characters.
    for name in (
        "Rick Sanchez",
        "Morty Smith"
    ):

        character = next(
            (
                c for c in downloaded["character"]
                if c.get("name") == name
                and int(c.get("id", 0)) < 1_000_000_000
                and int(c.get("id", 0)) <= 5
            ),
            None
        )

        if character:
            print(
                f"{name}: {len(character.get('episode', []))} episodes"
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
