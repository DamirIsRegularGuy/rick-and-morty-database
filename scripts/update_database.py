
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


BASE_URL = os.getenv(
    "SOURCE_API_URL",
    "https://rickandmortyapi.com/api"
).rstrip("/")

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data"

TIMEOUT = 30
MAX_RETRIES = 8
MAX_RETRY_DELAY_SECONDS = 120
PAGE_DELAY_SECONDS = 1.0

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "rick-and-morty-database-mirror/1.0",
    "Accept": "application/json",
})

RESOURCES = {
    "character": "characters.json",
    "episode": "episodes.json",
    "location": "locations.json",
}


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

                except (TypeError, ValueError, OverflowError):
                    pass

    return min(
        2 ** (attempt + 1),
        MAX_RETRY_DELAY_SECONDS
    )


def get_json(url: str) -> dict[str, Any]:
    """Download JSON with automatic retries and rate-limit handling."""

    last_error = None

    for attempt in range(MAX_RETRIES + 1):
        response = None

        try:
            response = SESSION.get(
                url,
                timeout=TIMEOUT
            )

            # Rate limit or temporary server errors
            if response.status_code in (429, 500, 502, 503, 504):

                if attempt >= MAX_RETRIES:
                    response.raise_for_status()

                wait_seconds = retry_delay(
                    response,
                    attempt
                )

                print(
                    f"API returned {response.status_code}. "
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


def download_resource(
    resource: str
) -> list[dict[str, Any]]:
    """Download all pages of an API resource."""

    url = f"{BASE_URL}/{resource}"

    records = []
    page_number = 0

    while url:

        page_number += 1

        print(
            f"Downloading {resource}, page {page_number}...",
            flush=True
        )

        payload = get_json(url)

        page_records = payload.get("results", [])

        if not isinstance(page_records, list):
            raise ValueError(
                f"Unexpected results format for {resource}"
            )

        records.extend(page_records)

        info = payload.get("info") or {}
        url = info.get("next")

        # Wait between pages to avoid API rate limits
        if url:
            time.sleep(PAGE_DELAY_SECONDS)

    return records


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


def main() -> int:

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    downloaded = {}

    # Download all resources before modifying existing files
    for resource, filename in RESOURCES.items():

        print(
            f"\nDownloading {resource}...",
            flush=True
        )

        records = download_resource(resource)

        destination = OUTPUT_DIR / filename

        # Do not overwrite existing data with an empty response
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

    # Save downloaded data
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

    # Save database metadata
    index = {
        "source": BASE_URL,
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
