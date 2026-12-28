"""HTML parser for bezoekbas.nl 'Verwacht baangebruik' posts (no HA imports)."""
from __future__ import annotations

import hashlib
import unicodedata
import json
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

TZ = ZoneInfo("Europe/Amsterdam")

SLOT_RE = re.compile(
    r"^\s*(?:Van|Tussen|Vanaf)?\s*(\d{1,2})[:.](\d{2})\s*(?:uur\s*)?(?:tot|en|t/m|-|–)\s*(\d{1,2})[:.](\d{2})\s*(?:uur)?\s*[:\-–]?\s*(.*)$",
    re.I | re.S,
)
TOKEN_RE = re.compile(
    r"\b(?P<kw>landen|landingen|landing|starten|starts|start)\b"
    r"|(?P<rw>[A-Za-z][A-Za-z\-]*baan)\s*\(\s*(?P<code>\d{2}[LRC]?)\s*\)",
    re.I,
)
HEADER_DATE_RE = re.compile(r"(\d{1,2})-(\d{1,2})-(\d{4})\s*\|\s*(\d{1,2}):(\d{2})")
NOTE_RE = re.compile(r"^\s*(Na|Vanaf|Tot|Voor)\s+\d{1,2}[:.]\d{2}", re.I)
MARKER_RE = re.compile(r"(\*+)\s*[;.,]?\s*$")


def _clean(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text.replace("\xa0", " ")).strip()


def _strip_emoji(text: str) -> str:
    return re.sub(r"^[^\wÀ-ÿ*]+", "", text).strip()


def parse_runways(text: str) -> tuple[list[dict], list[dict]]:
    """Split a combination text in landing and take-off runways."""
    landing: list[dict] = []
    takeoff: list[dict] = []
    role = None
    for m in TOKEN_RE.finditer(text):
        if m.group("kw"):
            role = "landing" if m.group("kw").lower().startswith("land") else "takeoff"
        elif role:
            rw = {"name": m.group("rw").capitalize(), "code": m.group("code").upper()}
            (landing if role == "landing" else takeoff).append(rw)
    return landing, takeoff


def _parse_slot_text(text: str) -> dict | None:
    m = SLOT_RE.match(text)
    if not m:
        return None
    h1, m1, h2, m2, rest = m.groups()
    rest = _clean(rest)
    marker = ""
    mm = MARKER_RE.search(rest)
    if mm:
        marker = mm.group(1)
        rest = rest[: mm.start()]
    rest = rest.rstrip(" ;.,")
    landing, takeoff = parse_runways(rest)
    return {
        "start_time": f"{int(h1):02d}:{m1}",
        "end_time": f"{int(h2):02d}:{m2}",
        "text": rest,
        "landing": landing,
        "takeoff": takeoff,
        "marker": marker,
    }


def _hm(value: str) -> time:
    h, m = (int(x) for x in value.split(":"))
    return time(0, m) if h >= 24 else time(h, m)


def _anchor_slots(slots: list[dict], published: datetime | None) -> None:
    """Give every slot an absolute start/end datetime (handles midnight)."""
    ref = published or datetime.now(TZ)
    day: date = ref.date()
    prev_start: datetime | None = None
    for idx, slot in enumerate(slots):
        start = datetime.combine(day, _hm(slot["start_time"]), TZ)
        if idx == 0 and start < ref - timedelta(hours=6):
            start += timedelta(days=1)  # e.g. a post about "morgen"
        if prev_start and start < prev_start:
            start += timedelta(days=1)
        end = datetime.combine(start.date(), _hm(slot["end_time"]), TZ)
        if slot["end_time"].startswith("24") or end <= start:
            end += timedelta(days=1)
        slot["start"] = start.isoformat()
        slot["end"] = end.isoformat()
        day = start.date()
        prev_start = start


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def parse_entry(
    html: str,
    url: str | None = None,
    title: str | None = None,
    published: str | None = None,
    modified: str | None = None,
) -> dict[str, Any]:
    """Parse one runway post (full page or REST content.rendered)."""
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")

    # ---- meta ---------------------------------------------------------
    h1 = soup.select_one("h1.c-header-page__title") or soup.find("h1")
    if h1:
        title = _clean(h1.get_text())
    elif not title:
        og = soup.find("meta", property="og:title")
        title = og["content"].replace(" - Bezoek BAS", "") if og else "Verwacht baangebruik"
    if not url:
        canon = soup.find("link", rel="canonical")
        url = canon["href"] if canon else None

    pub_dt: datetime | None = None
    hdr = soup.select_one(".c-header-page__date")
    if hdr and (m := HEADER_DATE_RE.search(hdr.get_text())):
        d, mo, y, h, mi = (int(x) for x in m.groups())
        pub_dt = datetime(y, mo, d, h, mi, tzinfo=TZ)
    ld_pub = ld_mod = None
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (ValueError, TypeError):
            continue
        for node in data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(node, dict) and node.get("@type") == "WebPage":
                ld_pub = node.get("datePublished")
                ld_mod = node.get("dateModified")
    pub_dt = pub_dt or _parse_dt(published) or _parse_dt(ld_pub)
    mod_meta = soup.find("meta", property="article:modified_time")
    mod_dt = _parse_dt(modified) or _parse_dt(mod_meta["content"] if mod_meta else None) or _parse_dt(ld_mod)

    # ---- body -----------------------------------------------------------
    root = soup.select_one(".c-detail__body__left") or soup.select_one(".c-detail__body") or soup
    weather = maintenance = intro = disclaimer = None
    notes: list[str] = []
    slots: list[dict] = []
    alt_groups: list[dict] = []
    section: str | None = None

    def current_group() -> dict:
        if not alt_groups:
            alt_groups.append({"marker": "*", "note": "", "items": []})
        return alt_groups[-1]

    for el in root.find_all(["p", "li"]):
        in_meta = el.find_parent(class_="c-post-meta-runway") is not None
        raw = el.get_text()
        text = _clean(raw.replace("\n", " "))
        if not text:
            continue

        if el.name == "li":
            slot = _parse_slot_text(text)
            if in_meta or section == "alternative":
                if slot:
                    current_group()["items"].append(slot)
            elif slot:
                slots.append(slot)
            else:
                notes.append(text)
            continue

        # paragraphs
        bold = el.find(class_="h-bold-text") or el.find(["strong", "b"])
        heading = _strip_emoji(_clean(bold.get_text())).rstrip(":") if bold else ""
        lines = [_clean(x) for x in raw.split("\n") if _clean(x)]
        hl0 = heading.lower()
        if not any(w in hl0 for w in ("disclaimer", "weer", "onderhoud")):
            line_slots = [sl for sl in (_parse_slot_text(x) for x in lines)
                          if sl and (sl["landing"] or sl["takeoff"])]
            if line_slots:
                target = current_group()["items"] if (in_meta or section == "alternative") else slots
                target.extend(line_slots)
                continue
        body = _clean(" ".join(lines[1:])) if len(lines) > 1 else ""
        hl = heading.lower()

        if NOTE_RE.match(text):
            notes.append(text)
        elif in_meta or (section == "alternative" and text.startswith("*")):
            mk = re.match(r"^(\*+)", text)
            alt_groups.append({"marker": mk.group(1) if mk else "*", "note": text, "items": []})
        elif "weersomstandigheden" in hl or hl.startswith("weer"):
            weather = body or text
        elif "onderhoud" in hl:
            maintenance = body or text
        elif "alternatief" in hl:
            section = "alternative"
        elif "disclaimer" in hl:
            disclaimer = body or text
            section = None
        elif "baangebruik" in hl:
            intro = body or text
            section = "slots"
        elif text.startswith("*"):
            mk = re.match(r"^(\*+)", text)
            alt_groups.append({"marker": mk.group(1) if mk else "*", "note": text, "items": []})
        else:
            notes.append(text)

    _anchor_slots(slots, pub_dt)
    for group in alt_groups:
        _anchor_slots(group["items"], pub_dt)

    # link alternatives to their slots
    for slot in slots:
        slot["alternatives"] = []
        if not slot["marker"]:
            continue
        groups = [g for g in alt_groups if g["marker"] == slot["marker"]] or alt_groups
        for g in groups:
            for item in g["items"]:
                if item["start_time"] == slot["start_time"]:
                    slot["alternatives"].append(
                        {"text": item["text"], "landing": item["landing"],
                         "takeoff": item["takeoff"], "note": g["note"]}
                    )
        slot["changes"] = []
    for slot in slots:
        slot.setdefault("changes", [])

    sig = json.dumps(
        [[s["start_time"], s["end_time"], s["text"], s["marker"]] for s in slots]
        + [[g["note"], [i["text"] for i in g["items"]]] for g in alt_groups]
        + [notes, weather, maintenance],
        ensure_ascii=False,
    )
    edited = bool(pub_dt and mod_dt and (mod_dt - pub_dt) > timedelta(minutes=2))

    return {
        "url": url,
        "title": title,
        "published": pub_dt.isoformat() if pub_dt else None,
        "modified": mod_dt.isoformat() if mod_dt else None,
        "is_update": "update" in (title or "").lower(),
        "edited": edited,
        "weather": weather,
        "maintenance": maintenance,
        "intro": intro,
        "notes": notes,
        "disclaimer": disclaimer,
        "slots": slots,
        "alternatives": alt_groups,
        "hash": hashlib.sha1(sig.encode()).hexdigest()[:12],
    }


def _sig(slot: dict) -> tuple:
    return (
        tuple(sorted(r["code"] for r in slot["landing"])),
        tuple(sorted(r["code"] for r in slot["takeoff"])),
    ) if (slot["landing"] or slot["takeoff"]) else (slot["text"].lower(),)


def mark_changes(entry: dict, baseline: dict | None, kind: str) -> int:
    """Flag slots whose runways differ from an overlapping slot in baseline."""
    if not baseline or not baseline.get("slots"):
        return 0
    count = 0
    for slot in entry["slots"]:
        s0, s1 = _parse_dt(slot.get("start")), _parse_dt(slot.get("end"))
        if not s0 or not s1:
            continue
        differing = []
        for old in baseline["slots"]:
            o0, o1 = _parse_dt(old.get("start")), _parse_dt(old.get("end"))
            if not o0 or not o1 or not (o0 < s1 and o1 > s0):
                continue
            if _sig(old) != _sig(slot):
                differing.append(f"{old['start_time']}–{old['end_time']}: {old['text']}")
        if differing:
            slot.setdefault("changes", []).append({"kind": kind, "previous": differing})
            count += 1
    return count


def parse_listing(html: str) -> list[str]:
    """Extract runway post URLs, newest first, from the overview page."""
    soup = BeautifulSoup(html, "html.parser")
    found: list[tuple[datetime | None, int, str]] = []
    for idx, a in enumerate(soup.select("a[href*='/runway/']")):
        href = a.get("href", "")
        if not re.search(r"/runway/[a-z0-9\-]+/?$", href):
            continue
        if href.startswith("/"):
            href = "https://bezoekbas.nl" + href
        dt = None
        date_el = a.select_one(".c-news-item__item__date")
        if date_el and (m := HEADER_DATE_RE.search(date_el.get_text())):
            d, mo, y, h, mi = (int(x) for x in m.groups())
            dt = datetime(y, mo, d, h, mi, tzinfo=TZ)
        if href not in [f[2] for f in found]:
            found.append((dt, idx, href))
    # slugs are not chronological (…-243 vs …-223), so sort on the shown date
    found.sort(key=lambda f: (f[0] is not None, f[0] or datetime.min.replace(tzinfo=TZ), -f[1]), reverse=True)
    return [f[2] for f in found]


def parse_og_description(html: str) -> dict:
    """Weather/maintenance from the (truncated) og:description meta tag."""
    soup = BeautifulSoup(html, "html.parser")
    tag = soup.find("meta", property="og:description")
    text = _clean((tag or {}).get("content", "") if tag else "")
    out: dict = {"weather": None, "maintenance": None, "notes": []}
    if not text:
        return out
    heads = {
        "weather": r"Verwachte weersomstandigheden",
        "maintenance": r"Onderhoudswerkzaamheden",
        "intro": r"Verwacht baangebruik",
    }
    pattern = "(" + "|".join(heads.values()) + ")"
    parts = re.split(pattern, text)
    current = None
    for part in parts:
        key = next((k for k, v in heads.items() if re.fullmatch(v, part)), None)
        if key:
            current = key
            continue
        body = part.strip()
        while body and unicodedata.category(body[-1])[0] in ("S", "M", "C", "Z"):
            body = body[:-1].rstrip()
        body = re.sub(r"\s*\[(?:&hellip;|…)\]\s*$", " …", body).strip()
        if current and body:
            out[current] = body
    out["notes"] = ["⚠️ Alleen een samenvatting beschikbaar; de tijdvakken konden niet worden opgehaald."]
    return out
