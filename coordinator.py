"""Fetching + change tracking for Bezoek BAS.

bezoekbas.nl is a React front-end: the post pages that HA downloads contain an
empty <div id="zmp_main">. The content therefore has to come from a source that
is rendered on the server: the WordPress REST API, the RSS feed, or (as a last
resort) the og:description meta tag. Every attempt is logged in
config/bezoekbas_debug/ so it is visible which source works.
"""
from __future__ import annotations

import html as htmllib
import json
import logging
import os
import re
from datetime import timedelta
from typing import Any
from xml.etree import ElementTree as ET

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import BASE_URL, DOMAIN, EVENT_NEW, EVENT_UPDATED, LIST_URL, STORAGE_KEY, STORAGE_VERSION
from .parser import SLOT_RE, mark_changes, parse_entry, parse_listing, parse_og_description

_LOGGER = logging.getLogger(__name__)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8",
}
NS = {"content": "http://purl.org/rss/1.0/modules/content/"}


def _strings(obj: Any, out: list[str]) -> None:
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _strings(v, out)


def _rest_to_html(item: dict) -> str:
    """Build parseable HTML from a REST item (content + custom fields)."""
    content = (item.get("content") or {}).get("rendered", "") if isinstance(item.get("content"), dict) else str(item.get("content") or "")
    extra: list[str] = []
    _strings({k: v for k, v in item.items() if k not in ("content", "excerpt", "title", "guid", "_links")}, extra)
    # custom fields may contain HTML blocks or plain slot lines
    html_blocks = [s for s in extra if "<p" in s or "<li" in s]
    alt_lines = [s for s in extra if SLOT_RE.match(htmllib.unescape(re.sub("<[^>]+>", "", s)).strip())]
    alt_note = next((s for s in extra if s.strip().startswith("*")), "")
    html = content + "".join(html_blocks)
    if alt_lines and not html_blocks:
        html += ('<div class="c-post-meta-runway"><p>' + htmllib.escape(alt_note) + "</p><ul>"
                 + "".join(f"<li>{htmllib.escape(s)}</li>" for s in alt_lines) + "</ul></div>")
    return f"<div class='c-detail__body__left'>{html}</div>"


class BezoekBasCoordinator(DataUpdateCoordinator[dict]):
    """Polls bezoekbas.nl and keeps history for change detection."""

    def __init__(self, hass: HomeAssistant, interval_min: int) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(minutes=interval_min))
        self.session = async_get_clientsession(hass)
        self.store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.history: dict = {}
        self.raw: dict[str, str] = {}
        self.log: list[str] = []
        self._rest_base: str | None = None
        self._rest_style: str | None = None  # "wp-json" or "rest_route"

    async def async_load(self) -> None:
        self.history = await self.store.async_load() or {}

    # ------------------------------------------------------------------ http
    async def _get(self, url: str, as_json: bool = False):
        async with self.session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            status = resp.status
            text = await resp.text()
        self.raw[url] = f"<!-- HTTP {status} -->\n{text}"
        if status >= 400:
            self.log.append(f"{status} {url}")
            raise UpdateFailed(f"HTTP {status}")
        self.log.append(f"{status} {url}")
        if as_json:
            return json.loads(text)
        return text

    async def _try(self, url: str, as_json: bool = False):
        try:
            return await self._get(url, as_json)
        except Exception as err:  # noqa: BLE001
            if not str(err).startswith("HTTP"):
                self.log.append(f"ERR {url}: {err}")
            return None

    def _rest_url(self, route: str, query: str = "", style: str | None = None) -> str:
        style = style or self._rest_style or "wp-json"
        if style == "rest_route":
            return f"{BASE_URL}/?rest_route={route}" + (f"&{query}" if query else "")
        return f"{BASE_URL}/wp-json{route}" + (f"?{query}" if query else "")

    # ----------------------------------------------------------------- REST
    async def _discover_rest(self) -> None:
        if self._rest_base:
            return
        for style in ("wp-json", "rest_route"):
            types = await self._try(self._rest_url("/wp/v2/types", style=style), True)
            if isinstance(types, dict) and types:
                self._rest_style = style
                for key, t in types.items():
                    if "runway" in key or "runway" in str((t or {}).get("rest_base", "")):
                        self._rest_base = (t or {}).get("rest_base") or key
                        return
                break
        # look for custom routes mentioning runway
        for style in ("wp-json", "rest_route"):
            index = await self._try(self._rest_url("/", style=style), True)
            if isinstance(index, dict) and index.get("routes"):
                self._rest_style = self._rest_style or style
                routes = [r for r in index["routes"] if "runway" in r.lower() and "(?P" not in r]
                self.log.append(f"REST routes met 'runway': {routes}")
                for r in routes:
                    if r.startswith("/wp/v2/"):
                        self._rest_base = r.split("/")[3]
                        return
                if routes:
                    self._rest_base = "route:" + routes[0]
                    return
                break
        self._rest_base = "runway"

    async def _rest_list(self) -> list[dict]:
        await self._discover_rest()
        base = self._rest_base or "runway"
        route = base[6:] if base.startswith("route:") else f"/wp/v2/{base}"
        for style in ([self._rest_style] if self._rest_style else []) + ["wp-json", "rest_route"]:
            data = await self._try(self._rest_url(route, "per_page=5&orderby=date&order=desc", style), True)
            if isinstance(data, dict):
                data = next((v for v in data.values() if isinstance(v, list)), None)
            if isinstance(data, list) and data and isinstance(data[0], dict):
                self._rest_style = style
                return data
        return []

    async def _rest_item(self, post_id: str | None, slug: str) -> dict | None:
        base = self._rest_base or "runway"
        if base.startswith("route:"):
            base = "runway"
        for style in ("wp-json", "rest_route"):
            if post_id:
                data = await self._try(self._rest_url(f"/wp/v2/{base}/{post_id}", "", style), True)
                if isinstance(data, dict) and data.get("content"):
                    return data
            data = await self._try(self._rest_url(f"/wp/v2/{base}", f"slug={slug}", style), True)
            if isinstance(data, list) and data:
                return data[0]
        return None

    # ------------------------------------------------------------------ feed
    async def _feed_items(self) -> list[dict]:
        for feed in (f"{BASE_URL}/runway/feed/", f"{BASE_URL}/feed/?post_type=runway",
                     f"{BASE_URL}/?feed=rss2&post_type=runway"):
            text = await self._try(feed)
            if not text or "<rss" not in text[:500]:
                continue
            try:
                root = ET.fromstring(text.encode())
            except ET.ParseError as err:
                self.log.append(f"feed parse {feed}: {err}")
                continue
            items = []
            for it in root.iter("item"):
                link = (it.findtext("link") or "").strip()
                if "/runway/" not in link:
                    continue
                items.append({
                    "url": link,
                    "title": it.findtext("title"),
                    "pubDate": it.findtext("pubDate"),
                    "html": it.findtext("content:encoded", namespaces=NS) or it.findtext("description") or "",
                })
            if items:
                return items
        return []

    # --------------------------------------------------------------- sitemap
    async def _sitemap_urls(self) -> list[str]:
        maps: list[str] = []
        index = await self._try(f"{BASE_URL}/sitemap_index.xml")
        if index:
            maps = re.findall(r"<loc>\s*([^<]*runway[^<]*sitemap[^<]*\.xml)\s*</loc>", index)
        if not maps:
            maps = [f"{BASE_URL}/runway-sitemap.xml"]
        # Yoast fills sitemap 1 first; the newest posts are in the highest number
        maps.sort(key=lambda u: int(m.group(1)) if (m := re.search(r"sitemap(\d+)\.xml", u)) else 1, reverse=True)
        pairs: list[tuple[str, str]] = []
        for sm in maps[:2]:
            xml = await self._try(sm)
            if xml:
                pairs += re.findall(r"<loc>\s*([^<]+?/runway/[^<]+?)\s*</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?", xml)
        pairs.sort(key=lambda p: p[1] or "", reverse=True)
        return [p[0] for p in pairs]

    # ------------------------------------------------------------ main logic
    async def _content_for(self, url: str, page_html: str | None, preset_html: str | None,
                           meta: dict) -> dict:
        """Return a parsed entry for url using the best available content."""
        page_entry = parse_entry(page_html, url=url) if page_html else None
        title = meta.get("title") or (page_entry or {}).get("title")
        published = meta.get("published") or (page_entry or {}).get("published")
        modified = meta.get("modified") or (page_entry or {}).get("modified")

        def _merge(entry: dict, how: str) -> dict:
            entry["url"] = url
            entry["title"] = title or entry.get("title")
            entry["published"] = published or entry.get("published")
            entry["modified"] = modified or entry.get("modified")
            entry["is_update"] = "update" in (entry["title"] or "").lower()
            entry["content_source"] = how
            return entry

        if page_entry and page_entry["slots"]:
            return _merge(page_entry, "page")
        if preset_html:
            entry = parse_entry(f"<div class='c-detail__body__left'>{preset_html}</div>", url=url, title=title,
                                published=published, modified=modified)
            if entry["slots"]:
                return _merge(entry, meta.get("preset_source", "preset"))
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        post_id = None
        if page_html and (m := re.search(r"[?&]p=(\d+)", page_html)):
            post_id = m.group(1)
        item = await self._rest_item(post_id, slug)
        if item:
            entry = parse_entry(_rest_to_html(item), url=url, title=title,
                                published=published or item.get("date"), modified=modified or item.get("modified"))
            if entry["slots"]:
                return _merge(entry, "rest")
        # last resort: og:description (truncated by WordPress)
        base = page_entry or parse_entry("<div></div>", url=url, title=title, published=published, modified=modified)
        if page_html:
            og = parse_og_description(page_html)
            base.update({k: v for k, v in og.items() if v})
        base["partial"] = True
        return _merge(base, "og:description")

    async def _fetch_latest(self) -> dict:
        # 1. REST list (has content + dates)
        items = await self._rest_list()
        if items:
            items.sort(key=lambda i: i.get("date") or "", reverse=True)
            it = items[0]
            url = it.get("link") or it.get("url")
            html = _rest_to_html(it)
            title = htmllib.unescape(re.sub("<[^>]+>", "", str((it.get("title") or {}).get("rendered", "")
                                                               if isinstance(it.get("title"), dict) else it.get("title") or "")))
            entry = parse_entry(html, url=url, title=title, published=it.get("date"), modified=it.get("modified"))
            if entry["slots"]:
                entry["content_source"] = "rest"
                return self._finish(entry, "rest", [i.get("link") for i in items])
            page = await self._try(url)
            return self._finish(await self._content_for(url, page, None, {"title": title, "published": it.get("date")}),
                                "rest", [i.get("link") for i in items])

        # 2. RSS feed (server rendered, usually full content)
        feed = await self._feed_items()
        if feed:
            from email.utils import parsedate_to_datetime
            for f in feed:
                try:
                    f["published"] = parsedate_to_datetime(f["pubDate"]).isoformat()
                except Exception:  # noqa: BLE001
                    f["published"] = None
            feed.sort(key=lambda f: f["published"] or "", reverse=True)
            top = feed[0]
            page = await self._try(top["url"])
            entry = await self._content_for(top["url"], page, top["html"],
                                            {"title": top["title"], "published": top["published"],
                                             "preset_source": "feed"})
            return self._finish(entry, "feed", [f["url"] for f in feed[:5]])

        # 3. URL lists without dates: sitemap index, then overview page
        urls = await self._sitemap_urls()
        source = "sitemap"
        if not urls:
            listing = await self._try(LIST_URL)
            urls = parse_listing(listing) if listing else []
            source = "listing"
        if not urls:
            raise UpdateFailed("Geen bericht gevonden. Pogingen: " + " | ".join(self.log[-15:]))

        # compare real publish dates (from ld+json in the page head)
        best_url, best_page, best_pub = None, None, ""
        for url in urls[:8]:
            page = await self._try(url)
            if not page:
                continue
            pub = parse_entry(page, url=url).get("published") or ""
            if pub > best_pub:
                best_url, best_page, best_pub = url, page, pub
        if not best_url:
            raise UpdateFailed("Kandidaat-berichten konden niet worden geladen")
        entry = await self._content_for(best_url, best_page, None, {})
        return self._finish(entry, source, urls[:8])

    def _finish(self, entry: dict, source: str, candidates: list) -> dict:
        entry["source"] = source
        entry["candidates"] = candidates
        entry.setdefault("partial", False)
        return entry

    def _dump_debug(self, entry: dict) -> None:
        try:
            folder = self.hass.config.path("bezoekbas_debug")
            os.makedirs(folder, exist_ok=True)
            for old in os.listdir(folder):
                os.remove(os.path.join(folder, old))
            for idx, (url, text) in enumerate(self.raw.items()):
                name = re.sub(r"[^a-z0-9]+", "_", url.lower().split("//", 1)[-1])[:80]
                with open(os.path.join(folder, f"{idx:02d}_{name}.txt"), "w", encoding="utf-8") as fh:
                    fh.write(f"<!-- {url} -->\n{text}")
            with open(os.path.join(folder, "parsed.json"), "w", encoding="utf-8") as fh:
                json.dump({**entry, "request_log": self.log}, fh, ensure_ascii=False, indent=2)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("debug dump failed: %s", err)

    # --------------------------------------------------------------- update
    async def _async_update_data(self) -> dict:
        self.raw, self.log = {}, []
        try:
            entry = await self._fetch_latest()
        except UpdateFailed:
            await self.hass.async_add_executor_job(self._dump_debug, {"error": True})
            raise
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(str(err)) from err
        if entry.get("partial"):
            _LOGGER.warning("Bezoek BAS: geen volledige inhoud gevonden voor %s (bronnen: %s)",
                            entry.get("url"), " | ".join(self.log))

        hist = self.history
        current = hist.get("current")
        prev_pub = hist.get("previous_publication")
        prev_ver = hist.get("previous_version")
        event = None
        if current is None:
            pass
        elif current.get("url") != entry["url"]:
            prev_pub, prev_ver, event = current, None, EVENT_NEW
        elif current.get("hash") != entry["hash"] and entry["slots"]:
            prev_ver, event = current, EVENT_UPDATED

        for slot in entry["slots"]:
            slot["changes"] = []
        entry["changes_vs_previous"] = mark_changes(entry, prev_pub, "previous")
        entry["changes_in_update"] = mark_changes(entry, prev_ver, "update")
        entry["revised"] = prev_ver is not None
        entry["previous_url"] = prev_pub.get("url") if prev_pub else None

        self.history = {"current": entry, "previous_publication": prev_pub, "previous_version": prev_ver}
        await self.store.async_save(self.history)
        await self.hass.async_add_executor_job(self._dump_debug, entry)

        if event:
            self.hass.bus.async_fire(event, {
                "title": entry["title"], "url": entry["url"], "published": entry["published"],
                "is_update": entry["is_update"],
                "changed_slots": entry["changes_vs_previous"] + entry["changes_in_update"],
            })
        return entry
