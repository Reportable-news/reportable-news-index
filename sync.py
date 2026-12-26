#!/usr/bin/env python3
"""Build a public Lede & Link index from Reportable's public RSS feed."""
import csv
import html
import io
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

FEED = "https://reportablenews.com/feeds.rss"
ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "releases.json"

class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)

def plain(fragment):
    parser = PlainText()
    parser.feed(fragment or "")
    return " ".join("".join(parser.parts).split())

def field(item, name):
    return (item.findtext(name) or "").strip()

def exclude(record):
    host = (urlsplit(record["url"]).hostname or "").lower()
    return host == "ugi.reportablenews.com" or bool(re.match(r"^UGI(?:\b|$)", record["issuer"], re.I))

def record(item):
    url = field(item, "link")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or re.search(r"[\s<>]", url):
        raise ValueError("Invalid public release URL")
    identifier = field(item, "guid")
    if not identifier or not field(item, "title"):
        raise ValueError("RSS item has no stable ID or headline")
    desc = field(item, "description")
    lede = re.search(r"<p\b[^>]*class=[\"']reportable-excerpt[\"'][^>]*>(.*?)</p>", desc, re.I | re.S)
    source = re.search(r"<p\b[^>]*>\s*Source:\s*<a\b[^>]*>(.*?)</a>", desc, re.I | re.S)
    published = parsedate_to_datetime(field(item, "pubDate"))
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    subjects = sorted({(c.text or "").strip() for c in item.findall("category") if c.attrib.get("domain", "").rstrip("/").endswith("/subject") and (c.text or "").strip()})
    return {"id": identifier, "headline": " ".join(html.unescape(field(item, "title")).split()),
            "issuer": plain(source.group(1)) if source else "", "published_at": published.astimezone(timezone.utc).isoformat(),
            "lede": plain(lede.group(1)) if lede else "", "url": url, "subject_codes": subjects}

def markdown(value):
    # Escape embedded Markdown and HTML from feed-provided text.
    return re.sub(r"([\\\[\]\*_#|])", r"\\\1", html.escape(value, quote=False))

def safe_cell(value):
    # Avoid evaluating a headline or source as a spreadsheet formula.
    value = str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value

def main():
    request = urllib.request.Request(FEED, headers={"User-Agent": "Reportable-News-Index/1.0", "Accept": "application/rss+xml,application/xml,text/xml"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(10_000_001)
    if len(data) > 10_000_000 or b"<!DOCTYPE" in data.upper():
        raise ValueError("RSS document exceeds limits or contains a doctype")
    channel = ET.fromstring(data).find("channel")
    if channel is None or not channel.findall("item"):
        raise ValueError("Expected a nonempty RSS channel; leaving existing index intact")
    prior = json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else []
    entries = {r["id"]: r for r in prior if not exclude(r)}
    excluded = 0
    for item in channel.findall("item"):
        r = record(item)
        if exclude(r):
            entries.pop(r["id"], None)
            excluded += 1
            continue
        entries = {key: val for key, val in entries.items() if key == r["id"] or val["url"] != r["url"]}
        entries[r["id"]] = r
    releases = sorted(entries.values(), key=lambda r: (r["published_at"], r["id"]), reverse=True)
    INDEX.write_text(json.dumps(releases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out = io.StringIO(newline="")
    fields = ["id", "headline", "issuer", "published_at", "lede", "url", "subject_codes"]
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for r in releases:
        writer.writerow({k: safe_cell(";".join(v) if isinstance(v, list) else v) for k, v in r.items()})
    (ROOT / "releases.csv").write_text(out.getvalue(), encoding="utf-8")
    lines = ["# Reportable News Index", "", "A public, machine-readable directory of corporate announcements distributed through Reportable. The original branded news release remains the source of record.", "", "- [Reportable](https://reportable.co/) | [Public RSS feed](https://reportablenews.com/feeds.rss)", "- [JSON index](releases.json) | [CSV download](releases.csv)", "", f"## Recent announcements ({len(releases)} indexed)", "", "Headlines, issuer, publication date and opening paragraph are taken from the RSS feed. For the complete announcement and supporting resources, follow the original release link.", ""]
    for r in releases[:20]:
        lines.extend([f"### [{markdown(r['headline'])}](<{r['url']}>)", "", f"{markdown(r['issuer']) or 'Issuer not supplied'} · {r['published_at'][:10]}", ""])
        if r["lede"]:
            lines.extend([markdown(r["lede"]), ""])
        lines.extend([f"[Read the full announcement](<{r['url']}>)", ""])
    lines.extend(["## About the index", "", "Updated automatically from the public RSS feed on a best-effort basis. Stable release IDs prevent duplicates. Subject codes, when present, are the feed's original classification codes. The index does not copy full release bodies, contact details or images. Previously indexed public entries are retained as the RSS window rotates; the original announcement is authoritative. For corrections or removal requests, please [contact Reportable](https://reportable.co/contact/).", "", "This repository is a release directory, not an endorsement of any announcement or claim.", ""])
    (ROOT / "README.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Read {len(channel.findall('item'))} items; excluded {excluded}; indexed {len(releases)} unique releases.")

if __name__ == "__main__":
    main()
