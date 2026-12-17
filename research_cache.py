#!/usr/bin/env python3
"""Local research cache for csconf-papers: abstracts index and on-demand PDFs."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
CACHE_DIR = ROOT / "cache"
ABSTRACTS_PATH = CACHE_DIR / "abstracts.json"
PDFS_DIR = ROOT / "pdfs"

S2_BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
S2_MATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search/match"
S2_BATCH_SIZE = 500
USER_AGENT = "csconf-papers-research-cache/1.0"


def paper_key(paper: Dict[str, Any]) -> str:
    """Stable identifier for a paper across data refreshes."""
    venue = paper.get("venue", "")
    year = paper.get("year", "")
    title = re.sub(r"\s+", " ", (paper.get("title") or "").strip().lower())
    digest = hashlib.sha1(f"{venue}|{year}|{title}".encode("utf-8")).hexdigest()[:12]
    return f"{year}/{venue}/{digest}"


def slugify(text: str, max_len: int = 80) -> str:
    """Create a filesystem-safe slug from a paper title."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip()).strip("-").lower()
    return (slug[:max_len].rstrip("-")) or "paper"


def extract_arxiv_id(paper: Dict[str, Any]) -> Optional[str]:
    """Return arXiv ID from arxiv_id field or an arxiv.org URL."""
    if paper.get("arxiv_id"):
        return str(paper["arxiv_id"]).strip()
    url = paper.get("url") or ""
    if "arxiv.org/" in url:
        m = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+(?:v\d+)?)", url)
        if m:
            return m.group(1)
    return None


def load_all_papers() -> List[Dict[str, Any]]:
    """Load all paper records from data/{year}/{VENUE}.json."""
    papers: List[Dict[str, Any]] = []
    for path in sorted(DATA_DIR.glob("*/*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        papers.extend(payload.get("papers", []))
    return papers


def load_abstracts() -> Dict[str, Any]:
    """Load existing abstracts cache or return an empty structure."""
    if ABSTRACTS_PATH.exists():
        return json.loads(ABSTRACTS_PATH.read_text(encoding="utf-8"))
    return {"schema": 1, "updated": None, "papers": {}}


def save_abstracts(cache: Dict[str, Any]) -> None:
    """Atomically write cache/abstracts.json."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache["updated"] = dt.date.today().isoformat()
    tmp = ABSTRACTS_PATH.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(ABSTRACTS_PATH)


def _request_with_retry(
    method: str,
    url: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    max_retries: int = 4,
    timeout: int = 30,
) -> Optional[bytes]:
    """Send an HTTP request with exponential backoff on 429/5xx."""
    if params:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urlencode(params)}"
    data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    headers = {"User-Agent": USER_AGENT}
    if json_body is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(max_retries):
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504):
                wait = int(exc.headers.get("Retry-After") or (2 ** (attempt + 1)))
                print(
                    f"[warn] HTTP {exc.code} on {url}, retrying in {wait}s...",
                    file=sys.stderr,
                )
                time.sleep(wait)
                continue
            if exc.code == 404:
                return None
            body = exc.read(200).decode("utf-8", errors="replace")
            print(f"[warn] HTTP {exc.code} on {url}: {body}", file=sys.stderr)
            return None
        except (URLError, TimeoutError, OSError) as exc:
            print(f"[warn] request error: {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    return None


def _base_entry(paper: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": paper.get("title"),
        "venue": paper.get("venue"),
        "year": paper.get("year"),
        "authors": [
            a.get("display_name") or a.get("name") for a in paper.get("authors", [])
        ],
        "doi": paper.get("doi"),
        "arxiv_id": extract_arxiv_id(paper),
        "url": paper.get("url"),
        "pdf_url": paper.get("pdf_url"),
        "pdf_source": paper.get("pdf_source"),
        "abstract": None,
        "abstract_source": None,
    }


def cmd_fetch_abstracts(args: argparse.Namespace) -> int:
    """Fetch abstracts into cache/abstracts.json (batch by DOI/arXiv, optional title match)."""
    papers = load_all_papers()
    cache = load_abstracts()
    entries: Dict[str, Dict[str, Any]] = cache.setdefault("papers", {})

    # Ensure every paper in data/ has an index entry (metadata always synced).
    id_lookup: List[tuple[str, str]] = []  # (key, s2_id)
    missing_id_keys: List[str] = []

    for paper in papers:
        key = paper_key(paper)
        existing = entries.get(key)
        entry = _base_entry(paper)
        if existing and existing.get("abstract"):
            entry["abstract"] = existing["abstract"]
            entry["abstract_source"] = existing.get("abstract_source")
        entries[key] = entry

        if entry["abstract"]:
            continue
        if entry["doi"]:
            id_lookup.append((key, f"DOI:{entry['doi']}"))
        elif entry["arxiv_id"]:
            id_lookup.append((key, f"ARXIV:{entry['arxiv_id']}"))
        else:
            missing_id_keys.append(key)

    fetched_batch = 0
    for start in range(0, len(id_lookup), S2_BATCH_SIZE):
        chunk = id_lookup[start : start + S2_BATCH_SIZE]
        ids = [s2_id for _, s2_id in chunk]
        raw = _request_with_retry(
            "POST",
            f"{S2_BATCH_URL}?fields=title,abstract,externalIds",
            json_body={"ids": ids},
        )
        if raw is None:
            continue
        results = json.loads(raw.decode("utf-8"))
        for (key, _), item in zip(chunk, results):
            if not item:
                continue
            abstract = (item.get("abstract") or "").strip()
            if abstract:
                entries[key]["abstract"] = abstract
                entries[key]["abstract_source"] = "semantic-scholar-batch"
                fetched_batch += 1
        time.sleep(1.5)

    fetched_title = 0
    budget = args.title_budget
    if budget > 0:
        for key in missing_id_keys[:budget]:
            title = entries[key]["title"]
            if not title:
                continue
            raw = _request_with_retry(
                "GET",
                S2_MATCH_URL,
                params={"query": title, "fields": "title,abstract"},
            )
            if raw is not None:
                data = json.loads(raw.decode("utf-8")).get("data") or []
                if data:
                    abstract = (data[0].get("abstract") or "").strip()
                    if abstract:
                        entries[key]["abstract"] = abstract
                        entries[key]["abstract_source"] = "semantic-scholar-title"
                        fetched_title += 1
            time.sleep(1.2)

    save_abstracts(cache)
    with_abs = sum(1 for v in entries.values() if v.get("abstract"))
    print(
        f"Indexed {len(entries)} papers -> {with_abs} with abstracts "
        f"(+{fetched_batch} batch, +{fetched_title} title). Saved to {ABSTRACTS_PATH}"
    )
    return 0


def local_pdf_path(entry: Dict[str, Any]) -> Path:
    """Compute the deterministic local PDF cache path for a paper."""
    year = str(entry.get("year") or "unknown")
    venue = str(entry.get("venue") or "unknown")
    slug = slugify(entry.get("title") or "paper")
    return PDFS_DIR / year / venue / f"{slug}.pdf"


def cmd_search(args: argparse.Namespace) -> int:
    """Search cached abstracts and metadata offline."""
    if not ABSTRACTS_PATH.exists():
        print(
            "cache/abstracts.json not found. Run `python3 research_cache.py fetch-abstracts` first "
            "(or search data/*/*.json directly).",
            file=sys.stderr,
        )
        return 1

    cache = load_abstracts()
    q = (args.query or "").lower()
    author_q = (args.author or "").lower()
    matches: List[tuple[str, Dict[str, Any]]] = []

    for key, entry in cache.get("papers", {}).items():
        if args.venue and (entry.get("venue") or "").lower() != args.venue.lower():
            continue
        if args.year and str(entry.get("year")) != str(args.year):
            continue
        if author_q:
            authors_text = " ".join(entry.get("authors") or []).lower()
            if author_q not in authors_text:
                continue
        if q:
            haystack = f"{entry.get('title') or ''}\n{entry.get('abstract') or ''}".lower()
            if q not in haystack:
                continue
        matches.append((key, entry))

    print(f"Found {len(matches)} matching papers (showing up to {args.limit}):\n")
    for key, entry in matches[: args.limit]:
        pdf_path = local_pdf_path(entry)
        pdf_state = "CACHED" if pdf_path.exists() else (entry.get("pdf_source") or "none")
        print(f"- [{entry.get('venue')} {entry.get('year')}] {entry.get('title')}")
        print(f"  key: {key} | pdf: {pdf_state} | arxiv: {entry.get('arxiv_id') or '-'}")
        if entry.get("abstract"):
            snippet = entry["abstract"][:320].replace("\n", " ")
            if len(entry["abstract"]) > 320:
                snippet += "..."
            print(f"  abstract: {snippet}")
        else:
            print("  abstract: (not cached)")
        print()
    return 0


def cmd_fetch_pdf(args: argparse.Namespace) -> int:
    """Download a paper PDF on demand into pdfs/{year}/{VENUE}/{slug}.pdf."""
    cache = load_abstracts()
    entries = cache.get("papers", {})
    if not entries:
        for p in load_all_papers():
            entries[paper_key(p)] = _base_entry(p)

    q = args.query.lower()
    candidates = []
    for key, entry in entries.items():
        if args.venue and (entry.get("venue") or "").lower() != args.venue.lower():
            continue
        if args.year and str(entry.get("year")) != str(args.year):
            continue
        if q in (entry.get("title") or "").lower() or q == key.lower():
            candidates.append((key, entry))

    if not candidates:
        print(f"No paper matched query: {args.query}", file=sys.stderr)
        return 1
    if len(candidates) > 1 and not args.first:
        print(f"Matched {len(candidates)} papers; narrow your query or pass --first:", file=sys.stderr)
        for key, entry in candidates[:10]:
            print(f"  [{entry.get('venue')} {entry.get('year')}] {entry.get('title')} ({key})", file=sys.stderr)
        return 1

    _, entry = candidates[0]
    target = local_pdf_path(entry)
    if target.exists() and not args.force:
        print(f"Already cached: {target}")
        return 0

    pdf_source = entry.get("pdf_source")
    pdf_url = entry.get("pdf_url")
    arxiv_id = entry.get("arxiv_id")

    download_urls: List[tuple[str, str]] = []
    if pdf_url and pdf_source != "publisher-doi":
        download_urls.append((pdf_source or "direct", pdf_url))
    if arxiv_id:
        download_urls.append(("arxiv-preprint", f"https://arxiv.org/pdf/{arxiv_id}.pdf"))

    if not download_urls:
        print(
            f"Cannot auto-fetch PDF (pdf_source={pdf_source}, no arxiv_id).\n"
            f"Please download manually from:\n  {entry.get('url') or pdf_url}\n"
            f"and save it to:\n  {target}",
            file=sys.stderr,
        )
        return 2

    for source_label, url in download_urls:
        print(f"Trying [{source_label}] {url} ...")
        req = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(req, timeout=60) as resp:
                content = resp.read()
                status = resp.status
        except HTTPError as exc:
            print(
                f"[warn] HTTP {exc.code} (host={urlparse(url).netloc})",
                file=sys.stderr,
            )
            continue
        except (URLError, TimeoutError, OSError) as exc:
            print(f"[warn] download failed: {exc}", file=sys.stderr)
            continue
        if status == 200 and content[:4] == b"%PDF":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            print(f"Saved ({source_label}): {target} ({len(content)} bytes)")
            return 0
        print(f"[warn] Unexpected response (status={status}, not PDF)", file=sys.stderr)

    print(
        f"All automated download attempts failed.\n"
        f"Please download manually from:\n  {entry.get('url') or pdf_url}\n"
        f"and save it to:\n  {target}",
        file=sys.stderr,
    )
    return 2


def cmd_status(_: argparse.Namespace) -> int:
    """Show cache statistics for abstracts and PDFs."""
    papers = load_all_papers()
    cache = load_abstracts()
    entries = cache.get("papers", {})
    with_abs = sum(1 for v in entries.values() if v.get("abstract"))
    cached_pdfs = list(PDFS_DIR.glob("*/*/*.pdf")) if PDFS_DIR.exists() else []

    print(f"Corpus papers in data/: {len(papers)}")
    print(f"Abstracts index ({ABSTRACTS_PATH}): {len(entries)} indexed, {with_abs} with abstract (updated: {cache.get('updated')})")
    print(f"Cached PDFs ({PDFS_DIR}): {len(cached_pdfs)} files")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    fa = sub.add_parser("fetch-abstracts", help="build/update cache/abstracts.json")
    fa.add_argument(
        "--title-budget",
        type=int,
        default=0,
        help="max per-title Semantic Scholar lookups for papers without DOI/arXiv (default: 0)",
    )
    fa.set_defaults(func=cmd_fetch_abstracts)

    sr = sub.add_parser("search", help="search cached abstracts offline")
    sr.add_argument("query", nargs="?", default="", help="keyword in title or abstract")
    sr.add_argument("--venue", help="filter by venue, e.g. OSDI")
    sr.add_argument("--year", type=int, help="filter by year, e.g. 2026")
    sr.add_argument("--author", help="filter by author substring")
    sr.add_argument("--limit", type=int, default=20, help="max results to show")
    sr.set_defaults(func=cmd_search)

    fp = sub.add_parser("fetch-pdf", help="download a paper PDF on demand to pdfs/")
    fp.add_argument("query", help="title substring or paper key")
    fp.add_argument("--venue", help="filter by venue")
    fp.add_argument("--year", type=int, help="filter by year")
    fp.add_argument("--first", action="store_true", help="download first match if multiple")
    fp.add_argument("--force", action="store_true", help="re-download even if cached")
    fp.set_defaults(func=cmd_fetch_pdf)

    st = sub.add_parser("status", help="show local cache statistics")
    st.set_defaults(func=cmd_status)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
