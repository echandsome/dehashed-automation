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

Add domains to `domains.txt` (one per line), then run:

```bash
python main.py
```

1. Log in when prompted (only needed the first time)
2. Complete Cloudflare verification in the browser if shown
3. The script processes each domain, downloads CSVs from every page, and waits 30 seconds between pages

## Output

CSV files are saved to a date folder:

```
downloads/2026-07-01/example.com_page_001.csv
downloads/2026-07-01/example.com_page_002.csv
downloads/2026-07-01/other.com_page_001.csv
...
```

## Session

Login cookies are saved in `cookies/` so later runs skip login.

To start fresh:

```bash
Remove-Item -Recurse -Force cookies
```
