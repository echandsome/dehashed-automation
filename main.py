"""DeHashed automation: login, search by domain, and download paginated CSV results."""

from __future__ import annotations

import getpass
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

LOGIN_URL = "https://app.dehashed.com/login?redirect=search"
SEARCH_URL = "https://app.dehashed.com/search"
DATA_DIR = Path(__file__).resolve().parent / "cookies"
DOWNLOADS_DIR = Path(__file__).resolve().parent / "downloads"
DOMAINS_FILE = Path(__file__).resolve().parent / "domains.txt"
PROFILE_DIR = DATA_DIR / "chrome_profile"
COOKIES_PATH = DATA_DIR / "dehashed.json"
PAGE_NAV_DELAY_SECONDS = 30

CLOUDFLARE_MARKERS = (
    "Performing security verification",
    "Verify you are human",
    "Just a moment",
    "Checking your browser",
)


def load_domains() -> list[str]:
    """Load domain names from domains.txt (one per line)."""
    if not DOMAINS_FILE.exists():
        print(f"domains.txt not found: {DOMAINS_FILE}", file=sys.stderr)
        sys.exit(1)

    domains: list[str] = []
    for line in DOMAINS_FILE.read_text(encoding="utf-8").splitlines():
        domain = line.strip()
        if domain and not domain.startswith("#"):
            domains.append(domain)

    if not domains:
        print("domains.txt has no domains.", file=sys.stderr)
        sys.exit(1)

    return domains


def prompt_credentials() -> tuple[str, str]:
    """Read email and password from the terminal."""
    email = input("Email: ").strip()
    if not email:
        print("Email is required.", file=sys.stderr)
        sys.exit(1)

    password = getpass.getpass("Password: ")
    if not password:
        print("Password is required.", file=sys.stderr)
        sys.exit(1)

    return email, password


def is_cloudflare_challenge(page: Page) -> bool:
    """Return True when Cloudflare is showing a bot-check page."""
    if "challenges.cloudflare.com" in page.url:
        return True

    try:
        body_text = page.locator("body").inner_text(timeout=3_000)
    except Exception:
        return False

    return any(marker in body_text for marker in CLOUDFLARE_MARKERS)


def wait_for_cloudflare(page: Page, timeout_ms: int = 300_000) -> None:
    """Pause automation until Cloudflare verification is completed in the browser."""
    if not is_cloudflare_challenge(page):
        return

    print()
    print("Cloudflare verification detected.")
    print("Complete the 'Verify you are human' checkbox in the browser window.")
    print("Waiting for verification to finish...")
    print()

    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if not is_cloudflare_challenge(page):
            page.wait_for_timeout(1_500)
            if not is_cloudflare_challenge(page):
                print("Cloudflare verification passed.")
                return
        page.wait_for_timeout(1_000)

    raise TimeoutError(
        "Cloudflare verification timed out. Complete the checkbox and run again."
    )


def is_login_page(page: Page) -> bool:
    """Return True when the login form is shown."""
    if "/login" in page.url:
        return True
    try:
        return page.locator('input[placeholder="Email"]').is_visible()
    except Exception:
        return False


def wait_for_auth_settled(page: Page, timeout_ms: int = 45_000) -> None:
    """Wait until the SPA finishes redirecting to login or the target page."""
    page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    wait_for_cloudflare(page)

    deadline = time.monotonic() + timeout_ms / 1000
    stable_search_checks = 0

    while time.monotonic() < deadline:
        if is_cloudflare_challenge(page):
            page.wait_for_timeout(500)
            continue

        if is_login_page(page):
            return

        if "/search" in page.url:
            stable_search_checks += 1
            if stable_search_checks >= 4:
                return
        else:
            stable_search_checks = 0

        page.wait_for_timeout(500)

    page.wait_for_load_state("networkidle", timeout=10_000)


def is_logged_in(page: Page) -> bool:
    """Return True only when we are on search and the login form is not visible."""
    if is_cloudflare_challenge(page):
        return False
    if is_login_page(page):
        return False
    return "/search" in page.url


def human_type(locator, text: str) -> None:
    """Type text with small delays to mimic real keyboard input."""
    locator.click()
    locator.fill("")
    locator.type(text, delay=60)


def safe_filename(name: str) -> str:
    """Convert a domain into a filesystem-safe folder name."""
    return re.sub(r"[^\w.\-]", "_", name)


def get_active_page_number(page: Page) -> int:
    """Return the currently active paginator page number."""
    active = page.locator("button.paginator-button.active")
    if active.count() == 0:
        return 1
    text = active.first.inner_text().strip()
    if text.isdigit():
        return int(text)
    return 1


def go_to_next_page(page: Page, current_page: int) -> bool:
    """Navigate to the next results page. Returns False when there is no next page."""
    next_number = current_page + 1
    numbered_next = page.locator("button.paginator-button", has_text=str(next_number))
    if numbered_next.count() > 0:
        numbered_next.first.click()
    else:
        paginator = page.locator(".col-auto").filter(
            has=page.locator("button.paginator-button")
        )
        if paginator.count() == 0:
            return False
        paginator.locator("button.paginator-button").last.click()

    try:
        page.wait_for_function(
            """(current) => {
                const active = document.querySelector('button.paginator-button.active');
                if (!active) return false;
                const text = active.textContent.trim();
                if (!/^\\d+$/.test(text)) return false;
                return parseInt(text, 10) > current;
            }""",
            arg=current_page,
            timeout=30_000,
        )
    except Exception:
        return False

    page.wait_for_load_state("networkidle", timeout=60_000)
    return True


def prepare_search_page(page: Page) -> None:
    """Open a fresh search page before running a new domain query."""
    page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
    wait_for_auth_settled(page)

    if not is_logged_in(page):
        raise RuntimeError(
            f"Session expired. Could not reach search page. Current URL: {page.url}"
        )

    page.locator('input.search-input[placeholder="Search"]').wait_for(
        state="visible", timeout=60_000
    )
    page.locator("button.search-button").first.wait_for(state="visible", timeout=60_000)


def download_csv(page: Page, download_dir: Path, page_number: int, domain: str) -> Path:
    """Click Download CSV and save the file for the current page."""
    download_button = page.locator("button.csv-button", has_text="Download CSV")
    download_button.wait_for(state="visible", timeout=120_000)

    with page.expect_download(timeout=120_000) as download_info:
        download_button.click()

    download = download_info.value
    filename = f"{safe_filename(domain)}_page_{page_number:03d}.csv"
    destination = download_dir / filename
    download.save_as(destination)
    print(f"Saved {destination}")
    return destination


def search_domain(page: Page, domain: str) -> None:
    """Run a domain search and wait for results."""
    prepare_search_page(page)

    search_input = page.locator('input.search-input[placeholder="Search"]')
    human_type(search_input, domain)

    page.locator("button.search-button").first.click()
    page.wait_for_load_state("networkidle", timeout=120_000)
    page.locator("button.csv-button", has_text="Download CSV").wait_for(
        state="visible", timeout=120_000
    )
    print(f"Search results loaded for {domain}.")


def download_all_pages(page: Page, domain: str, download_dir: Path) -> list[Path]:
    """Download CSV from every paginated results page."""
    download_dir.mkdir(parents=True, exist_ok=True)

    saved_files: list[Path] = []
    page_number = get_active_page_number(page)

    while True:
        print(f"Downloading page {page_number}...")
        saved_files.append(download_csv(page, download_dir, page_number, domain))

        if not go_to_next_page(page, page_number):
            print("No more pages.")
            break

        print(f"Waiting {PAGE_NAV_DELAY_SECONDS}s before next download...")
        time.sleep(PAGE_NAV_DELAY_SECONDS)

        next_page = get_active_page_number(page)
        if next_page <= page_number:
            print("No more pages.")
            break
        page_number = next_page

    print(f"Downloaded {len(saved_files)} file(s) to {download_dir}")
    return saved_files


def login(page: Page, email: str, password: str) -> None:
    """Fill the login form and submit."""
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
    wait_for_cloudflare(page)

    email_input = page.locator('input[placeholder="Email"]')
    email_input.wait_for(state="visible", timeout=60_000)
    human_type(email_input, email)

    password_input = page.locator('input[placeholder="Password"]')
    human_type(password_input, password)

    page.locator("button.button.button-default.full-width", has_text="Log In").click()

    page.wait_for_url(lambda url: "/login" not in url, timeout=60_000)
    wait_for_auth_settled(page)

    if not is_logged_in(page):
        raise RuntimeError("Login failed. Check your email and password.")


def save_session(context: BrowserContext) -> None:
    """Persist cookies and local storage as a backup alongside the Chrome profile."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=str(COOKIES_PATH))
    print(f"Session backup saved to {COOKIES_PATH}")


def create_context(playwright: Playwright, headless: bool = False) -> BrowserContext:
    """Launch real Chrome with a persistent profile and reduced automation signals."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    launch_kwargs = {
        "user_data_dir": str(PROFILE_DIR),
        "headless": headless,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-infobars",
        ],
        "ignore_default_args": ["--enable-automation"],
        "locale": "en-US",
        "no_viewport": True,
        "accept_downloads": True,
    }

    last_error: Exception | None = None
    for channel in ("chrome", "msedge", None):
        try:
            kwargs = dict(launch_kwargs)
            if channel:
                kwargs["channel"] = channel
                print(f"Launching {channel} with persistent profile...")
            else:
                print("Launching bundled Chromium (install Chrome for best results)...")

            context = playwright.chromium.launch_persistent_context(**kwargs)
            break
        except Exception as exc:
            last_error = exc
    else:
        raise RuntimeError(
            "Could not launch a browser. Install Google Chrome and try again."
        ) from last_error

    context.add_init_script(
        """
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined,
        });
        window.chrome = window.chrome || { runtime: {} };
        """
    )

    if COOKIES_PATH.exists():
        try:
            context.add_cookies(
                json.loads(COOKIES_PATH.read_text(encoding="utf-8"))["cookies"]
            )
            print(f"Imported session cookies from {COOKIES_PATH}")
        except (KeyError, ValueError, OSError):
            pass

    print(f"Using browser profile: {PROFILE_DIR}")
    return context


def run(headless: bool = False) -> None:
    if headless:
        print(
            "Warning: headless mode is often blocked by Cloudflare. "
            "Use visible browser mode for login.",
            file=sys.stderr,
        )

    domains = load_domains()
    download_dir = DOWNLOADS_DIR / date.today().isoformat()
    print(f"Loaded {len(domains)} domain(s) from {DOMAINS_FILE.name}")
    print(f"Downloads will be saved to {download_dir}")

    with sync_playwright() as playwright:
        context = create_context(playwright, headless=headless)
        page = context.pages[0] if context.pages else context.new_page()

        try:
            page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
            wait_for_auth_settled(page)

            if not is_logged_in(page):
                print("No valid session found. Logging in...")
                email, password = prompt_credentials()
                login(page, email, password)
                save_session(context)

                if not is_logged_in(page):
                    page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
                    wait_for_auth_settled(page)
            else:
                print("Reused saved session (skipped login).")

            if not is_logged_in(page):
                raise RuntimeError(
                    f"Could not reach the search page. Current URL: {page.url}"
                )

            print(f"Ready on search page: {page.url}")

            for index, domain in enumerate(domains, start=1):
                print(f"\n[{index}/{len(domains)}] Processing {domain}...")
                search_domain(page, domain)
                download_all_pages(page, domain, download_dir)

            input("Press Enter to close the browser...")

        finally:
            context.close()


if __name__ == "__main__":
    run(headless=False)
