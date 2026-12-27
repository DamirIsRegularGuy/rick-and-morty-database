#!/usr/bin/env python3
"""Download the public Rick and Morty API dataset and save it as static JSON files."""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_URL = os.getenv("SOURCE_API_URL", "https://rickandmortyapi.com/api").rstrip("/")
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data"
RESOURCES = ("character", "episode", "location")
TIMEOUT = 30
MAX_RETRIES = 3


def get_json(url: str) -> dict[str, Any]:
    """GET JSON with a few retries for transient network/API errors."""
    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(url, timeout=TIMEOUT)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError(f"Expected a JSON object from {url}")
            return payload
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)

    raise RuntimeError(f"Could not download {url}: {last_error}") from last_error


def download_resource(resource: str) -> list[dict[str, Any]]:
    """Download all pages of one API resource."""
    url: str | None = f"{BASE_URL}/{resource}"
    records: list[dict[str, Any]] = []

    while url:
        payload = get_json(url)
        page_records = payload.get("results", [])
        if not isinstance(page_records, list):
            raise ValueError(f"Unexpected 'results' format for {resource}")

        records.extend(page_records)
        info = payload.get("info") or {}
        url = info.get("next")

    return records


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    downloaded: dict[str, list[dict[str, Any]]] = {}

    # Download everything first. If one resource fails, existing files remain untouched.
    for resource in RESOURCES:
        print(f"Downloading {resource}...")
        records = download_resource(resource)

        # Avoid replacing a valid local dataset with an unexpected empty response.
        destination = OUTPUT_DIR / f"{resource}s.json"
        if not records and destination.exists():
            raise RuntimeError(
                f"API returned zero {resource} records; keeping existing {destination}"
            )

        downloaded[resource] = records
        print(f"  Received {len(records)} records")

    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    file_names = {
        "character": "characters.json",
        "episode": "episodes.json",
        "location": "locations.json",
    }

    for resource, records in downloaded.items():
        write_json(
            OUTPUT_DIR / file_names[resource],
            {
                "info": {"count": len(records)},
                "results": records,
            },
        )

    index = {
        "source": BASE_URL,
        "generated_at": generated_at,
        "counts": {resource: len(records) for resource, records in downloaded.items()},
        "files": file_names,
    }
    write_json(OUTPUT_DIR / "index.json", index)

    print(f"\nDatabase updated successfully in: {OUTPUT_DIR}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
