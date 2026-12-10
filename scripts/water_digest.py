#!/usr/bin/env python3
"""Daily water research digest for WaterWorks Journal.

Pulls newly published open-access water research from free APIs, removes
duplicates by DOI, and writes:
  articles/digest-YYYY-MM-DD.html   one page per day
  articles/index.html               archive of all digests
  index.html                        "Latest research" block (between markers)
  sitemap.xml                       regenerated
  data/digest-seen.json             DOIs already posted
  data/digests.json                 all digests (source of truth for pages)

Copyright rule: every item links to the original. An abstract excerpt is shown
ONLY when the article licence is CC BY (any version, incl. CC BY-SA). Anything
else gets title, authors, journal and link only.

Sources (all free):
  - Crossref REST API: MDPI Water + IWA Publishing journals (by ISSN)
  - DOAJ API: fully open-access journals, keyword search
  - OpenAlex API: CC BY works by keyword (only if OPENALEX_API_KEY is set)

Standard library only. Usage:
  python scripts/water_digest.py               # fetch + build
  python scripts/water_digest.py --fixture F   # build from a saved JSON list (tests)
  python scripts/water_digest.py --rebuild     # rebuild pages from data/digests.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://www.waterworksjournal.com"
UA = "WaterWorksJournalDigest/1.0 (+https://www.waterworksjournal.com)"
MAX_ITEMS = int(os.environ.get("DIGEST_MAX_ITEMS", "12"))
LOOKBACK_DAYS = int(os.environ.get("DIGEST_LOOKBACK_DAYS", "3"))

# Journals that are 100% about water: no keyword filter needed.
CROSSREF_JOURNALS = {
    "2073-4441": "Water (MDPI)",
    "0273-1223": "Water Science & Technology (IWA)",
    "1606-9749": "Water Supply (IWA)",
    "1477-8920": "Journal of Water and Health (IWA)",
    "2040-2244": "Journal of Water and Climate Change (IWA)",
    "1998-9563": "Hydrology Research (IWA)",
    "1464-7141": "Journal of Hydroinformatics (IWA)",
    "1751-231X": "Water Practice & Technology (IWA)",
    "2616-6518": "H2Open Journal (IWA)",
    "2709-6092": "Water Reuse (IWA)",
}

KEYWORDS = [
    "water", "irrigation", "hydrolog", "flood", "groundwater", "aquifer",
    "wastewater", "drainage", "salinity", "watershed", "catchment", "river",
    "rainfall", "drought", "desalination", "sanitation", "stormwater",
    "reservoir", "sewer", "hydraulic",
]
DOAJ_QUERY = ('bibjson.title:(irrigation OR groundwater OR wastewater OR flood '
              'OR watershed OR hydrology OR "water supply" OR "water treatment" '
              'OR desalination OR stormwater OR "water resources")')
OPENALEX_SEARCH = ("irrigation|groundwater|wastewater|flood|watershed|"
                   "hydrology|desalination|stormwater")

TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")


# ----------------------------------------------------------------- helpers
def get_json(url: str, timeout: int = 40, tries: int = 4):
    """GET JSON, waiting and retrying on rate limits (429) and 5xx errors."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if attempt == tries - 1 or not (err.code == 429 or err.code >= 500):
                raise
            wait = err.headers.get("Retry-After")
            time.sleep(int(wait) if wait and wait.isdigit() else 5 * (attempt + 1))


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = TAG_RE.sub(" ", html.unescape(text))
    text = re.sub(r"^\s*(abstract|summary)[:.\s]+", "", text.strip(), flags=re.I)
    return SPACE_RE.sub(" ", text).strip()


def excerpt(abstract: str, max_words: int = 60) -> str:
    """First one or two sentences, capped at max_words."""
    sentences = re.split(r"(?<=[.!?])\s+", abstract)
    out = ""
    for s in sentences:
        if len((out + " " + s).split()) > max_words:
            break
        out = (out + " " + s).strip()
        if len(out.split()) >= 30:
            break
    if not out:
        out = " ".join(abstract.split()[:max_words]) + "…"
    return out


def is_cc_by(license_text: str) -> bool:
    """True for CC BY / CC BY-SA (any version). False for NC, ND, unknown."""
    t = (license_text or "").lower()
    if re.search(r"creativecommons\.org/licenses/by(-sa)?/", t):
        return True
    t = re.sub(r"[-_]", " ", t)
    return bool(re.search(r"\bcc by( sa)?\b(?! nc)(?! nd)", t)) and " nc" not in t and " nd" not in t


def relevant(item: dict) -> bool:
    blob = (item["title"] + " " + item.get("abstract", "")).lower()
    return any(k in blob for k in KEYWORDS)


def norm_doi(doi: str) -> str:
    doi = (doi or "").strip().lower()
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)


# ----------------------------------------------------------------- sources
def from_crossref(since: dt.date) -> list[dict]:
    items = []
    for issn, name in CROSSREF_JOURNALS.items():
        params = {
            "filter": f"issn:{issn},from-pub-date:{since.isoformat()},type:journal-article",
            "rows": "40",
            "sort": "published",
            "order": "desc",
            "select": "DOI,title,abstract,author,license,published,container-title,URL",
        }
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
        try:
            data = get_json(url)
        except Exception as e:  # one journal failing must not stop the run
            print(f"[crossref] {name}: {e}", file=sys.stderr)
            continue
        for w in data.get("message", {}).get("items", []):
            title = clean((w.get("title") or [""])[0])
            doi = norm_doi(w.get("DOI", ""))
            if not title or not doi:
                continue
            lic = " ".join(l.get("URL", "") for l in w.get("license", []) or [])
            parts = (w.get("published") or {}).get("date-parts", [[None]])[0]
            date = "-".join(f"{p:02d}" if i else str(p) for i, p in enumerate(parts) if p)
            items.append({
                "doi": doi,
                "title": title,
                "authors": [" ".join(x for x in (a.get("given"), a.get("family")) if x)
                            for a in (w.get("author") or [])][:6],
                "journal": clean((w.get("container-title") or [name])[0]) or name,
                "date": date,
                "url": f"https://doi.org/{doi}",
                "license": lic,
                "abstract": clean(w.get("abstract")),
                "source": "Crossref",
                "trusted_topic": True,
            })
        print(f"[crossref] {name}: ok", file=sys.stderr)
        time.sleep(2)  # stay well under Crossref's public rate limit
    return items


def from_doaj(since: dt.date) -> list[dict]:
    q = urllib.parse.quote(DOAJ_QUERY, safe="")
    url = f"https://doaj.org/api/search/articles/{q}?pageSize=100&sort=created_date:desc"
    try:
        data = get_json(url)
    except Exception as e:
        print(f"[doaj] {e}", file=sys.stderr)
        return []
    items = []
    for r in data.get("results", []):
        created = (r.get("created_date") or "")[:10]
        if created and created < since.isoformat():
            continue
        b = r.get("bibjson", {})
        doi = norm_doi(next((i.get("id", "") for i in b.get("identifier", []) if i.get("type", "").lower() == "doi"), ""))
        link = next((l.get("url") for l in b.get("link", []) if l.get("type") == "fulltext"), "")
        lic = " ".join(l.get("type", "") + " " + l.get("url", "") for l in (b.get("journal", {}).get("license") or []))
        title = clean(b.get("title"))
        if not title or not (doi or link):
            continue
        items.append({
            "doi": doi or link,
            "title": title,
            "authors": [a.get("name", "") for a in b.get("author", [])][:6],
            "journal": clean(b.get("journal", {}).get("title")) or "DOAJ journal",
            "date": created or f"{b.get('year', '')}",
            "url": f"https://doi.org/{doi}" if doi else link,
            "license": lic,
            "abstract": clean(b.get("abstract")),
            "source": "DOAJ",
            "trusted_topic": False,
        })
    print(f"[doaj] {len(items)} items", file=sys.stderr)
    return items


def from_openalex(since: dt.date) -> list[dict]:
    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if not key:
        print("[openalex] skipped (no OPENALEX_API_KEY secret)", file=sys.stderr)
        return []
    params = {
        "filter": (f"from_publication_date:{since.isoformat()},type:article,"
                   f"best_oa_location.license:cc-by,title_and_abstract.search:{OPENALEX_SEARCH}"),
        "per_page": "50",
        "sort": "publication_date:desc",
        "api_key": key,
    }
    try:
        data = get_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params))
    except Exception as e:
        print(f"[openalex] {e}", file=sys.stderr)
        return []
    items = []
    for w in data.get("results", []):
        doi = norm_doi(w.get("doi") or "")
        title = clean(w.get("title"))
        if not doi or not title:
            continue
        inv = w.get("abstract_inverted_index") or {}
        words = sorted(((p, word) for word, ps in inv.items() for p in ps))
        loc = w.get("best_oa_location") or {}
        items.append({
            "doi": doi,
            "title": title,
            "authors": [a.get("author", {}).get("display_name", "") for a in w.get("authorships", [])][:6],
            "journal": ((loc.get("source") or {}).get("display_name")) or "Open-access journal",
            "date": w.get("publication_date", ""),
            "url": f"https://doi.org/{doi}",
            "license": loc.get("license") or "",
            "abstract": clean(" ".join(word for _, word in words)),
            "source": "OpenAlex",
            "trusted_topic": False,
        })
    print(f"[openalex] {len(items)} items", file=sys.stderr)
    return items


# ----------------------------------------------------------------- selection
def select(items: list[dict], seen: dict) -> list[dict]:
    picked, dois, titles = [], set(), set()
    # Prefer CC BY items with abstracts (richer pages), then the rest.
    items = sorted(items, key=lambda i: i["date"], reverse=True)  # newest first
    items = sorted(items, key=lambda i: (not is_cc_by(i["license"]), not i["abstract"]))  # stable
    per_journal: dict[str, int] = {}
    for it in items:
        doi = norm_doi(it["doi"])
        tkey = re.sub(r"\W+", "", it["title"].lower())[:80]
        if doi in seen or doi in dois or tkey in titles:
            continue
        if not it.get("trusted_topic") and not relevant(it):
            continue
        if per_journal.get(it["journal"], 0) >= 4:  # keep the mix varied
            continue
        cc = is_cc_by(it["license"])
        picked.append({
            "doi": doi,
            "title": clean(it["title"]),
            "authors": [a for a in it["authors"] if a],
            "journal": it["journal"],
            "date": it["date"],
            "url": it["url"],
            "cc_by": cc,
            "license": it["license"],
            "excerpt": excerpt(it["abstract"]) if (cc and it["abstract"]) else "",
            "source": it["source"],
        })
        dois.add(doi)
        titles.add(tkey)
        per_journal[it["journal"]] = per_journal.get(it["journal"], 0) + 1
        if len(picked) >= MAX_ITEMS:
            break
    return picked


# ----------------------------------------------------------------- rendering
HEAD = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{url}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<meta property="og:type" content="website">
<meta property="og:site_name" content="WaterWorks Journal">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta name="twitter:card" content="summary">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:wght@400;600;700&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/assets/style.css">
{jsonld}
</head>
<body>

<div class="title-bar">
  <div class="wrap">
    <p class="title-bar-name"><a href="/">WaterWorks Journal</a></p>
  </div>
</div>

<nav class="site-nav">
  <div class="wrap">
    <a href="/">Journal Home</a>
    <a href="/articles/">Research Digest</a>
    <a href="/#about">About</a>
    <a href="/submit.html">Submit</a>
  </div>
</nav>
"""
FOOT = """
<footer>
  <div class="wrap">
    <span>© {year} WaterWorks Journal</span>
    <span>waterworksjournal.com</span>
  </div>
</footer>

</body>
</html>
"""
e = html.escape


def nice_date(d: str) -> str:
    return dt.date.fromisoformat(d).strftime("%d %B %Y").lstrip("0")


def licence_label(it: dict) -> str:
    if it["cc_by"]:
        return "Open access · CC BY"
    return "See publisher for licence"


def item_html(it: dict) -> str:
    authors = ", ".join(it["authors"][:3]) + (" et al." if len(it["authors"]) > 3 else "")
    out = [
        '<div class="article-item">',
        f'  <div class="kicker">{e(it["journal"])} · {e(licence_label(it))}</div>',
        f'  <h2 class="digest-title"><a href="{e(it["url"])}" target="_blank" rel="noopener">{e(it["title"])}</a></h2>',
    ]
    if authors:
        out.append(f'  <div class="byline">{e(authors)}</div>')
    if it["excerpt"]:
        out.append(f'  <p class="digest-excerpt">{e(it["excerpt"])}</p>')
        out.append('  <p class="digest-credit">Excerpt from the original abstract, '
                   f'© the authors, reused under a Creative Commons Attribution licence. '
                   f'<a href="{e(it["url"])}" target="_blank" rel="noopener">Read the full article</a>.</p>')
    else:
        out.append(f'  <p class="digest-credit"><a href="{e(it["url"])}" target="_blank" rel="noopener">'
                   'Read the article at the publisher</a>.</p>')
    out.append("</div>")
    return "\n".join(out)


def digest_page(d: dict) -> str:
    url = f"{SITE}/articles/digest-{d['date']}.html"
    title = f"Water research digest, {nice_date(d['date'])} — WaterWorks Journal"
    topics = ", ".join(sorted({it["journal"] for it in d["items"]})[:4])
    desc = (f"{len(d['items'])} new open-access water engineering papers for {nice_date(d['date'])}, "
            f"from {topics}. Short summaries with links to the originals.")[:300]
    ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": title,
        "url": url,
        "datePublished": d["date"],
        "isPartOf": {"@id": f"{SITE}/#website"},
        "mainEntity": {
            "@type": "ItemList",
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": i + 1,
                    "item": {
                        "@type": "ScholarlyArticle",
                        "headline": it["title"][:250],
                        "url": it["url"],
                        "sameAs": it["url"],
                        "author": [{"@type": "Person", "name": a} for a in it["authors"][:6]],
                        "isPartOf": {"@type": "Periodical", "name": it["journal"]},
                        **({"datePublished": it["date"]} if re.match(r"^\d{4}-\d{2}-\d{2}$", it["date"]) else {}),
                        **({"license": it["license"].split()[0]} if it["cc_by"] and it["license"].startswith("http") else {}),
                    },
                }
                for i, it in enumerate(d["items"])
            ],
        },
    }
    body = [
        HEAD.format(title=e(title), desc=e(desc), url=url,
                    jsonld='<script type="application/ld+json">\n' + json.dumps(ld, ensure_ascii=False, indent=1) + "\n</script>"),
        '<div class="wrap page-header">',
        '  <div class="kicker">Research Digest</div>',
        f'  <h1 class="digest-h1">Water research digest: {e(nice_date(d["date"]))}</h1>',
        f'  <p>{len(d["items"])} newly published papers on water, irrigation, flood and wastewater engineering, '
        'picked from open-access journals. These papers are published elsewhere, not in WaterWorks Journal; '
        'each title links to the original.</p>',
        "</div>",
        '<div class="wrap digest-list">',
        "\n".join(item_html(it) for it in d["items"]),
        f'<p class="digest-nav"><a href="/articles/">← All digests</a></p>',
        "</div>",
        FOOT.format(year=d["date"][:4]),
    ]
    return "\n".join(body)


def archive_page(digests: list[dict]) -> str:
    url = f"{SITE}/articles/"
    title = "Water Research Digest archive — WaterWorks Journal"
    desc = "Daily digest of new open-access water engineering research: irrigation, floods, groundwater, wastewater and more."
    rows = "\n".join(
        f'<div class="article-item"><div class="kicker">{len(d["items"])} papers</div>'
        f'<h2 class="digest-title"><a href="/articles/digest-{d["date"]}.html">Water research digest: {e(nice_date(d["date"]))}</a></h2>'
        f'<div class="byline">{e("; ".join(it["title"] for it in d["items"][:2]))[:220]}…</div></div>'
        for d in digests
    ) or "<p>The first digest will appear here soon.</p>"
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "name": title, "url": url,
          "isPartOf": {"@id": f"{SITE}/#website"}}
    return "\n".join([
        HEAD.format(title=e(title), desc=e(desc), url=url,
                    jsonld='<script type="application/ld+json">' + json.dumps(ld) + "</script>"),
        '<div class="wrap page-header">',
        '  <div class="kicker">Research Digest</div>',
        '  <h1 class="digest-h1">Water Research Digest</h1>',
        f'  <p>{e(desc)} Updated every day. Papers are published elsewhere; each digest links to the originals.</p>',
        "</div>",
        f'<div class="wrap digest-list">\n{rows}\n</div>',
        FOOT.format(year=dt.date.today().year),
    ])


def homepage_block(digests: list[dict]) -> str:
    if not digests:
        return ""
    d = digests[0]
    lis = "\n".join(
        f'      <div class="article-item">\n        <div class="kicker">External · {e(it["journal"])}</div>\n'
        f'        <h3><a href="{e(it["url"])}" target="_blank" rel="noopener">{e(it["title"])}</a></h3>\n      </div>'
        for it in d["items"][:5]
    )
    return (
        '    <div id="digest" style="margin-top: 56px;">\n'
        '      <h2 style="font-family: var(--display); font-size: 22px; font-weight: 600; margin-bottom: 6px;">Latest Water Research</h2>\n'
        f'      <p style="font-size: 13px; color: #4B5563; margin-bottom: 24px;">New open-access papers from other journals, {e(nice_date(d["date"]))}. '
        f'<a href="/articles/digest-{d["date"]}.html">See all {len(d["items"])} with summaries</a> · <a href="/articles/">Archive</a></p>\n'
        f"{lis}\n    </div>\n"
    )


def write_sitemap(digests: list[dict]) -> None:
    today = dt.date.today().isoformat()
    urls = [(f"{SITE}/", digests[0]["date"] if digests else today),
            (f"{SITE}/submit.html", None),
            (f"{SITE}/articles/", digests[0]["date"] if digests else today)]
    urls += [(f"{SITE}/articles/digest-{d['date']}.html", d["date"]) for d in digests]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, mod in urls:
        lines.append(f"  <url><loc>{loc}</loc>" + (f"<lastmod>{mod}</lastmod>" if mod else "") + "</url>")
    lines.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(digests: list[dict]) -> None:
    digests.sort(key=lambda d: d["date"], reverse=True)
    art = ROOT / "articles"
    art.mkdir(exist_ok=True)
    for d in digests:
        (art / f"digest-{d['date']}.html").write_text(digest_page(d), encoding="utf-8")
    (art / "index.html").write_text(archive_page(digests), encoding="utf-8")
    idx = ROOT / "index.html"
    txt = idx.read_text(encoding="utf-8")
    start, end = "<!-- DIGEST:START -->", "<!-- DIGEST:END -->"
    if start in txt and end in txt:
        pre, rest = txt.split(start, 1)
        _, post = rest.split(end, 1)
        idx.write_text(pre + start + "\n" + homepage_block(digests) + "    " + end + post, encoding="utf-8")
    write_sitemap(digests)


# ----------------------------------------------------------------- main
def load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", help="JSON list of raw items to use instead of the APIs")
    ap.add_argument("--rebuild", action="store_true", help="only rebuild pages from data/digests.json")
    ap.add_argument("--date", help="digest date (default: today UTC)")
    args = ap.parse_args()

    seen_p, dig_p = ROOT / "data/digest-seen.json", ROOT / "data/digests.json"
    seen: dict = load(seen_p, {})
    digests: list = load(dig_p, [])
    today = args.date or dt.datetime.now(dt.timezone.utc).date().isoformat()

    if not args.rebuild:
        since = dt.date.fromisoformat(today) - dt.timedelta(days=LOOKBACK_DAYS)
        if args.fixture:
            raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        else:
            raw = from_crossref(since) + from_doaj(since) + from_openalex(since)
        print(f"fetched {len(raw)} raw items", file=sys.stderr)
        picked = select(raw, seen)
        print(f"picked {len(picked)} new items", file=sys.stderr)
        if picked:
            digests = [d for d in digests if d["date"] != today]
            digests.append({"date": today, "items": picked})
            for it in picked:
                seen[it["doi"]] = today
        # forget DOIs older than 365 days to keep the file small
        cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=365)).isoformat()
        seen = {k: v for k, v in seen.items() if v >= cutoff}
        seen_p.parent.mkdir(exist_ok=True)
        seen_p.write_text(json.dumps(seen, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        dig_p.write_text(json.dumps(sorted(digests, key=lambda d: d["date"], reverse=True),
                                    indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    build(digests)
    return 0


if __name__ == "__main__":
    sys.exit(main())
