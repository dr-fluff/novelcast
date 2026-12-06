import re
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from novelcast.services.scrapers.royalroad import fetch_royalroad_html

_SOURCE_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NovelCast/1.0)"}


def _image_value(element) -> str | None:
    values = (
        element.get("content"),
        element.get("src"),
        element.get("data-src"),
        element.get("data-original"),
        element.get("data-lazy-src"),
        element.get("srcset", "").split(",")[0].strip().split(" ")[0],
        *re.findall(r"""this\.src\s*=\s*['"]([^'"]+)['"]""", element.get("onerror", ""), re.I),
    )
    for value in values:
        if not value:
            continue
        image_url = urlparse(value)
        if image_url.path.rstrip("/").lower().endswith("/anon.jpg"):
            continue
        return value
    return None


def _first_image(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        for element in soup.select(selector):
            image = _image_value(element)
            if image:
                return image
    return None


def _normalized_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _author_name_matches(candidate_name: str, expected_name: str) -> bool:
    candidate = _normalized_name(candidate_name)
    expected = _normalized_name(expected_name)
    return bool(candidate and expected and (candidate == expected or candidate in expected or expected in candidate))


def _fiction_author_profile_url(
    soup: BeautifulSoup, source_url: str, expected_author_name: str | None
) -> str | None:
    candidates: dict[str, set[str]] = {}
    for link in soup.select("a[href*='/profile/']"):
        href = link.get("href")
        if not href:
            continue
        profile_url = urljoin(source_url, href)
        parsed_url = urlparse(profile_url)
        hostname = (parsed_url.hostname or "").lower()
        if hostname not in {"royalroad.com", "www.royalroad.com"}:
            continue
        path_parts = [part for part in parsed_url.path.split("/") if part]
        if len(path_parts) < 2 or path_parts[0] != "profile" or not path_parts[1].isdigit():
            continue
        canonical_url = f"{parsed_url.scheme}://{parsed_url.netloc}/profile/{path_parts[1]}"
        candidates.setdefault(canonical_url, set()).add(link.get_text(" ", strip=True))

    if len(candidates) == 1:
        return next(iter(candidates))
    if expected_author_name:
        matches = [
            url
            for url, names in candidates.items()
            if any(_author_name_matches(name, expected_author_name) for name in names)
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def _extract_author_profile(
    soup: BeautifulSoup, source_url: str, expected_author_name: str | None = None
) -> dict:
    profile_root = soup.select_one(".rrl-profile") or soup
    is_patreon = (urlparse(source_url).hostname or "").lower().endswith("patreon.com")
    if is_patreon:
        avatar_images = list(profile_root.select("img[class*='avatar']"))
        matching_images = [
            element
            for element in avatar_images
            if expected_author_name
            and element.get("alt")
            and _author_name_matches(element["alt"], expected_author_name)
        ]
        image = next(
            (value for element in matching_images for value in [_image_value(element)] if value),
            None,
        )
        if not image:
            image = next(
                (value for element in avatar_images for value in [_image_value(element)] if value),
                None,
            )
    else:
        image = _first_image(
            profile_root,
            [
                ".profile-picture-container img[data-type='avatar']",
                "img[data-type='avatar']",
                ".profile-avatar img",
                ".profile-image img",
                "img[alt*='avatar' i]",
            ],
        )
    name = None
    for selector in (".profile-name", "h1", "meta[property='og:title']"):
        element = profile_root.select_one(selector)
        if element:
            name = element.get("content") or element.get_text(" ", strip=True)
            if name:
                break

    bio = None
    for selector in (
        ".profile-bio",
        "[class*='profile-bio']",
        ".profile-description",
        ".profile-about",
        ".author-bio",
        "#profile-bio",
        ".bio",
        "meta[property='og:description']",
        "meta[name='description']",
    ):
        element = profile_root.select_one(selector)
        if element:
            bio = element.get("content") or element.get_text(" ", strip=True)
            if bio:
                break

    links_by_url = {}
    for element in profile_root.select("a[href]"):
        href = urljoin(source_url, element["href"])
        parsed_link = urlparse(href)
        if parsed_link.scheme not in {"http", "https"} or not parsed_link.hostname:
            continue
        hostname = parsed_link.hostname.lower()
        if hostname == "royalroad.com" or hostname.endswith(".royalroad.com"):
            continue
        if is_patreon and (hostname == "patreon.com" or hostname.endswith(".patreon.com")):
            continue
        label = element.get_text(" ", strip=True) or hostname.removeprefix("www.")
        links_by_url[href] = {"label": label, "url": href}

    return {
        "name": name,
        "bio": bio or None,
        "picture_url": urljoin(source_url, image) if image else None,
        "links": list(links_by_url.values()),
    }


async def fetch_author_profile(source_url: str, expected_author_name: str | None = None) -> dict:
    parsed = urlparse(source_url)
    hostname = (parsed.hostname or "").lower()
    if hostname not in {"royalroad.com", "www.royalroad.com", "patreon.com", "www.patreon.com"}:
        return {"name": None, "bio": None, "picture_url": None, "links": []}

    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers=_SOURCE_HEADERS) as client:
        if hostname.endswith("royalroad.com"):
            if "/profile/" in parsed.path:
                profile_url = source_url
            else:
                html = await fetch_royalroad_html(client, source_url)
                fiction_soup = BeautifulSoup(html, "html.parser")
                profile_url = _fiction_author_profile_url(fiction_soup, source_url, expected_author_name)
                if not profile_url:
                    return {"name": None, "bio": None, "picture_url": None, "links": []}

            profile_html = await fetch_royalroad_html(client, profile_url)
            soup = BeautifulSoup(profile_html, "html.parser")
        else:
            response = await client.get(source_url)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            profile_url = source_url

    profile = _extract_author_profile(soup, profile_url, expected_author_name)
    profile_host = urlparse(profile_url).hostname or hostname
    profile_label = "Royal Road profile" if profile_host.endswith("royalroad.com") else "Patreon profile"
    profile["links"].insert(0, {"label": profile_label, "url": profile_url})
    return profile


def merge_author_profile(author: dict, profile: dict) -> dict:
    links_by_url = {
        link["url"]: {"label": link["label"], "url": link["url"]}
        for link in author.get("links", [])
        if link.get("url") and link.get("label")
    }
    links_by_url.update({link["url"]: link for link in profile.get("links", []) if link.get("url")})
    return {
        "name": author["name"],
        "bio": author.get("bio") or profile.get("bio"),
        "picture_path": author.get("picture_path") or profile.get("picture_url"),
        "links": list(links_by_url.values()),
    }
