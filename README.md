# DeHashed Automation

Python script to log in to [DeHashed](https://app.dehashed.com), search by domain, and download all paginated CSV results.

## Requirements

- Python 3.10+
- Google Chrome (recommended)

## Setup

```bash
pip install -r requirements.txt
playwright install chromium
```

## Usage

```bash
python main.py
```

1. Enter a **domain** (e.g. `example.com`)
2. Log in when prompted (only needed the first time)
3. Complete Cloudflare verification in the browser if shown
4. The script searches, downloads CSVs from every page, and waits 30 seconds between pages

## Output

CSV files are saved to:

```
downloads/<domain>/<domain>_page_001.csv
downloads/<domain>/<domain>_page_002.csv
...
```

## Session

Login cookies are saved in `cookies/` so later runs skip login.

To start fresh:

```bash
Remove-Item -Recurse -Force cookies
```
