"""Free RSS news: Bangladesh + world headlines. No API key needed."""
import asyncio
import re
import xml.etree.ElementTree as ET
from html import unescape

import httpx

FEEDS = {
    "bangladesh": [
        ("Prothom Alo (English)", "https://en.prothomalo.com/feed"),
        ("The Daily Star", "https://www.thedailystar.net/frontpage/rss.xml"),
        ("Dhaka Tribune", "https://www.dhakatribune.com/feed"),
        ("bdnews24", "https://bdnews24.com/?widgetName=rssfeed&widgetId=1150&getXmlFeed=true"),
    ],
    "world": [
        ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
        ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
        ("The Guardian World", "https://www.theguardian.com/world/rss"),
    ],
}

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JarvisAgent/0.1; personal dashboard)"}


def _clean(text: str | None, limit: int = 280) -> str:
    if not text:
        return ""
    text = unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _parse(xml_text: str, source: str, limit: int) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    # RSS 2.0 <item> and Atom <entry> (namespace-agnostic via local name).
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        fields = {}
        for child in el:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "link" and child.get("href"):
                fields["link"] = child.get("href")
            elif name in ("title", "link", "description", "summary", "pubDate", "published", "updated"):
                fields.setdefault(name, child.text or "")
        title = _clean(fields.get("title"), 200)
        if not title:
            continue
        items.append(
            {
                "source": source,
                "title": title,
                "link": (fields.get("link") or "").strip(),
                "summary": _clean(fields.get("description") or fields.get("summary")),
                "published": _clean(fields.get("pubDate") or fields.get("published") or fields.get("updated"), 60),
            }
        )
        if len(items) >= limit:
            break
    return items


async def _fetch_one(client: httpx.AsyncClient, source: str, url: str, limit: int) -> tuple[list[dict], str | None]:
    try:
        resp = await client.get(url, headers=_HEADERS, follow_redirects=True, timeout=12)
        resp.raise_for_status()
        return _parse(resp.text, source, limit), None
    except Exception as exc:  # one dead feed must not break the rest
        return [], f"{source}: {type(exc).__name__}"


async def fetch_news(category: str = "all", per_feed: int = 6) -> dict:
    if category in FEEDS:
        feeds = FEEDS[category]
    else:
        feeds = FEEDS["bangladesh"] + FEEDS["world"]
    async with httpx.AsyncClient(trust_env=False) as client:
        results = await asyncio.gather(*[_fetch_one(client, s, u, per_feed) for s, u in feeds])
    items, errors = [], []
    for feed_items, error in results:
        items.extend(feed_items)
        if error:
            errors.append(error)
    return {"items": items, "errors": errors}
