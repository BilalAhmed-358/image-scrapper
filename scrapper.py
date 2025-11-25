import argparse
import asyncio
import csv
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import aiohttp
from bs4 import BeautifulSoup
import requests

# How many pages to fetch at once
CONCURRENCY = 20
SITEMAP_NS = {"ns": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def get_desktop_path() -> Path:
    """
    Try to resolve the user's Desktop folder in a cross-platform way.
    Falls back to current working directory if Desktop doesn't exist.
    """
    home = Path.home()
    desktop = home / "Desktop"
    if desktop.exists():
        return desktop
    # Fallback (e.g. unusual Windows/OneDrive setup)
    return Path.cwd()


def parse_sitemap_urls(sitemap_url: str) -> list[str]:
    """
    Download sitemap XML from HTTPS URL and extract all <loc> URLs.
    """
    print(f"Downloading sitemap from: {sitemap_url}")
    resp = requests.get(sitemap_url, timeout=20)
    resp.raise_for_status()

    # Parse XML from content
    root = ET.fromstring(resp.content)

    urls = []
    for url_tag in root.findall("ns:url", SITEMAP_NS):
        loc = url_tag.find("ns:loc", SITEMAP_NS)
        if loc is not None and loc.text:
            urls.append(loc.text.strip())
    print(f"Found {len(urls)} URLs in sitemap.")
    return urls


async def fetch_and_extract(session: aiohttp.ClientSession,
                            url: str,
                            sem: asyncio.Semaphore) -> tuple[str, list[str]]:
    """
    Fetch a product page and extract image URLs from
    div[id^="MagicToolboxSelectors"] a.mt-thumb-switcher
    """
    async with sem:
        print(f"Fetching: {url}")
        try:
            async with session.get(url, timeout=20) as resp:
                if resp.status != 200:
                    print(f"  ! Non-200 status for {url}: {resp.status}")
                    return url, []
                html = await resp.text()
        except Exception as e:
            print(f"  ! Error fetching {url}: {e}")
            return url, []

    # Parse HTML with BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")

    # Find MagicToolbox container
    # ID value changes per product, but it always starts with MagicToolboxSelectors
    div = soup.select_one('div[id^="MagicToolboxSelectors"]')
    if not div:
        print(f"  ! No MagicToolboxSelectors div found for {url}")
        return url, []

    image_links: list[str] = []
    for a in div.select("a.mt-thumb-switcher"):
        # Prefer data-image, fallback to href
        link = a.get("data-image") or a.get("href")
        if link:
            image_links.append(link)

    print(f"  ✓ {url}: {len(image_links)} images")
    return url, image_links


async def main_async(sitemap_url: str, output_csv_path: Path):
    urls = parse_sitemap_urls(sitemap_url)

    sem = asyncio.Semaphore(CONCURRENCY)
    rows: list[tuple[str, list[str]]] = []
    max_images = 0

    async with aiohttp.ClientSession() as session:
        tasks = [fetch_and_extract(session, u, sem) for u in urls]

        # Process as results come in
        for coro in asyncio.as_completed(tasks):
            url, images = await coro
            rows.append((url, images))
            if len(images) > max_images:
                max_images = len(images)

    # Prepare CSV header based on max number of images
    fieldnames = ["url"] + [f"image{i}" for i in range(1, max_images + 1)]

    print(f"\nWriting CSV to: {output_csv_path}")
    with output_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(fieldnames)
        for url, images in rows:
            # Pad images list so all rows have same number of columns
            padded = images + [""] * (max_images - len(images))
            writer.writerow([url] + padded)

    print("Done.")


def main():
    parser = argparse.ArgumentParser(
        description="Scrape product image URLs from a Naheed sitemap."
    )
    parser.add_argument(
        "sitemap_url",
        help="HTTPS URL to the XML sitemap (e.g. https://www.naheed.pk/pub/media/sitemap_002.xml)",
    )
    args = parser.parse_args()

    # Resolve output path on Desktop
    desktop = get_desktop_path()
    output_csv_path = desktop / f"scrapped_images_({args.sitemap_url.split('/')[-1]}).csv"

    # Run async main
    asyncio.run(main_async(args.sitemap_url, output_csv_path))


if __name__ == "__main__":
    main()