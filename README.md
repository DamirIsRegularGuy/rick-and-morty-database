# Rick and Morty Database

A static JSON snapshot of the public [Rick and Morty API](https://rickandmortyapi.com/).
GitHub Actions refreshes the files automatically once per day. No personal server or database is required.

## JSON files

After the first successful workflow run, these files will be available:

- Characters: `https://raw.githubusercontent.com/DamirIsRegularGuy/rick-and-morty-database/main/data/characters.json`
- Episodes: `https://raw.githubusercontent.com/DamirIsRegularGuy/rick-and-morty-database/main/data/episodes.json`
- Locations: `https://raw.githubusercontent.com/DamirIsRegularGuy/rick-and-morty-database/main/data/locations.json`
- Index and update metadata: `https://raw.githubusercontent.com/DamirIsRegularGuy/rick-and-morty-database/main/data/index.json`

The resource files keep the familiar API-style shape:

```json
{
  "info": {
    "count": 826
  },
  "results": []
}
```

The example count above is illustrative; the actual count depends on the source API when the workflow runs.

## Repository structure

```text
.
├── .github/
│   └── workflows/
│       └── update-database.yml
├── data/
│   ├── characters.json
│   ├── episodes.json
│   ├── locations.json
│   └── index.json
├── scripts/
│   └── update_database.py
├── .gitignore
├── README.md
└── requirements.txt
```

The `data/` files are created by the first workflow run; they do not need to be added manually.

## Run the update

1. Open the repository on GitHub.
2. Go to **Actions**.
3. Select **Update Rick and Morty database**.
4. Click **Run workflow**.

The workflow also runs automatically every day at 06:20 UTC. GitHub may delay scheduled workflows during periods of high load.

## Run locally

Requires Python 3.10 or newer.

```bash
python -m venv .venv
```

Activate the environment:

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Windows Command Prompt:

```bat
.venv\Scripts\activate.bat
```

Linux/macOS:

```bash
source .venv/bin/activate
```

Install dependencies and run:

```bash
pip install -r requirements.txt
python scripts/update_database.py
```

## Important limitation

This project currently mirrors the data exposed by the original public API. If that API does not contain newer episodes or characters, this updater cannot invent or retrieve them. Adding newer franchise data requires integrating another data source (for example, TMDB) and mapping its fields into this JSON format.

## Attribution

This repository is an independent data mirror and is not affiliated with or endorsed by the creators of Rick and Morty or the maintainers of the source API. Data is fetched from the public Rick and Morty API; consult that API's terms and attribution requirements before redistributing or using the data in a published application.
