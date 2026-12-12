# novelcast/services/scrapers/royalroad.py

import logging
import os

import httpx
from bs4 import BeautifulSoup

from .base import ScrapedResult
from .exceptions import ScraperUnavailableError

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; NovelCast/1.0)",
}

# Royal Road sits behind Anubis, which blocks plain HTTP clients. Pages are
# fetched through the local FlareSolverr-compatible shim (anubis_shim.py).
SHIM_URL = os.environ.get("NOVELCAST_ANUBIS_SHIM_URL", "http://127.0.0.1:8192/v1")
SHIM_TIMEOUT_MS = 180000


async def fetch_royalroad_html(client: httpx.AsyncClient, url: str) -> str:
    """Fetch RoyalRoad HTML through the required Anubis shim.

    Never fall back to direct requests: a challenge page could otherwise
    be mistaken for a successful search with zero results.
    """
    try:
        resp = await client.post(
            SHIM_URL,
            json={
                "cmd": "request.get",
                "url": url,
                "maxTimeout": SHIM_TIMEOUT_MS,
            },
            timeout=(SHIM_TIMEOUT_MS / 1000) + 10,
        )
        resp.raise_for_status()

        data = resp.json()

        if not isinstance(data, dict):
            raise ValueError("Invalid shim response")

        if data.get("status") != "ok":
            raise ValueError(data.get("message") or "Shim returned an unsuccessful response")

        html = data.get("solution", {}).get("response")

        if not isinstance(html, str) or not html.strip():
            raise ValueError("Shim returned an empty HTML response")

        return html

    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        message = (
            "RoyalRoad search is unavailable because the Anubis shim "
            f"could not fetch the page: {exc}"
        )

        raise ScraperUnavailableError(
            source="royalroad",
            message=message,
        ) from exc


async def scrape_fiction_search(client: httpx.AsyncClient, url: str) -> list[ScrapedResult]:
    html = await fetch_royalroad_html(client, url)
    soup = BeautifulSoup(html, "html.parser")
    results = []

    for row in soup.select(".fiction-list-item"):
        title_el = row.select_one(".fiction-title")
        author_el = row.select_one(".author-name") or row.select_one("[title~='by']")
        cover_el = row.select_one("img")
        desc_el = row.select_one(".fiction-description, .description")
        link_el = row.select_one("a[href*='/fiction/']")

        if not title_el or not link_el:
            continue

        results.append(
            ScrapedResult(
                site="royalroad",
                kind="fiction",
                title=title_el.get_text(strip=True),
                author=author_el.get_text(strip=True) if author_el else None,
                cover_url=cover_el.get("src") if cover_el else None,
                description=desc_el.get_text(strip=True)[:300] if desc_el else None,
                url="https://www.royalroad.com" + link_el["href"],
            )
        )

    return results


async def scrape_author_search(client: httpx.AsyncClient, url: str) -> list[ScrapedResult]:
    html = await fetch_royalroad_html(client, url)
    soup = BeautifulSoup(html, "html.parser")
    results = []

    for row in soup.select(".fiction-list-item"):
        title_el = row.select_one(".fiction-title")
        author_el = row.select_one(".author-name")
        cover_el = row.select_one("img")
        desc_el = row.select_one(".fiction-description, .description")
        link_el = row.select_one("a[href*='/fiction/']")

        if not title_el or not link_el:
            continue

        results.append(
            ScrapedResult(
                site="royalroad",
                kind="fiction",
                title=title_el.get_text(strip=True),
                author=author_el.get_text(strip=True) if author_el else None,
                cover_url=cover_el.get("src") if cover_el else None,
                description=desc_el.get_text(strip=True)[:300] if desc_el else None,
                url="https://www.royalroad.com" + link_el["href"],
            )
        )

    return results


async def scrape_fiction_detail(client: httpx.AsyncClient, url: str) -> ScrapedResult | None:
    """Scrape a single fiction page for cover, title, author, description."""
    html = await fetch_royalroad_html(client, url)
    soup = BeautifulSoup(html, "html.parser")

    title_el = soup.select_one(".fiction-title, h1.font-white")
    author_el = soup.select_one("a[href*='/profile/']")
    cover_meta = soup.select_one('meta[property="og:image"]') or soup.select_one('meta[name="twitter:image"]')
    cover_el = soup.select_one(".cover-art img") or soup.select_one("img.thumbnail")
    desc_el = soup.select_one(".description .prose, .fiction-description")

    if not title_el:
        return None

    cover_url = ((cover_meta.get("content") or "").strip() if cover_meta else None) or (
        cover_el.get("src") if cover_el else None
    )

    return ScrapedResult(
        site="royalroad",
        kind="fiction",
        title=title_el.get_text(strip=True),
        author=author_el.get_text(strip=True) if author_el else None,
        cover_url=cover_url,
        description=desc_el.get_text(strip=True)[:300] if desc_el else None,
        url=url,
    )


async def scrape_author_detail(client: httpx.AsyncClient, url: str):
    html = await fetch_royalroad_html(client, url)
    soup = BeautifulSoup(html, "html.parser")

    results = []

    # RoyalRoad author pages reliably contain fiction links
    for link in soup.select("a[href*='/fiction/']"):
        href = link.get("href")
        if not href:
            continue

        full_url = "https://www.royalroad.com" + href

        results.append(
            ScrapedResult(
                site="royalroad",
                kind="fiction",
                title=link.get_text(strip=True),
                url=full_url,
            )
        )

    # remove duplicates
    unique = {r.url: r for r in results}

    return list(unique.values())


# end of file
