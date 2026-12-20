"""Offline-first bibliographic metadata, with explicit opt-in public lookup."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import __version__
from .storage import load_strict_json

SCHEMA = "openmollab.references/v1"
FILE_LIMIT = 16 * 1024 * 1024
RESPONSE_LIMIT = 4 * 1024 * 1024
MAX_ROWS = 10_000
MAX_DEPTH = 32
MAX_QUERY = 200
MAX_PAGE = 50
TIMEOUT = 8
_USER_AGENT = f"OpenMolLab/{__version__} (https://github.com/007xf/OpenMolLab)"
_PROVIDERS = {
    "crossref": "https://api.crossref.org/works",
    "europepmc": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
}
_DOI = re.compile(r"10\.[0-9]{4,9}/[!-~]{1,240}", re.ASCII)
_PMID = re.compile(r"[1-9][0-9]{0,11}")
_ARXIV = re.compile(r"(?:[0-9]{4}\.[0-9]{4,5}|[a-z][a-z.-]+/[0-9]{7})(?:v[1-9][0-9]{0,5})?", re.IGNORECASE)
_YEAR = re.compile(r"[12][0-9]{3}")
_DOI_PREFIX = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", re.IGNORECASE)
_ARXIV_PREFIX = re.compile(r"^(?:arxiv:\s*|https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/)", re.IGNORECASE)


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    bounded = value[:limit * 4]
    return " ".join("".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in bounded).split())[:limit]


def _matching(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _first_text(values: Iterable[Any], limit: int) -> str:
    for value in values:
        if isinstance(value, list):
            value = next((item for item in value if isinstance(item, str) and item.strip()), "")
        result = _text(value, limit)
        if result:
            return result
    return ""


def _doi(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 320:
        return ""
    result = _DOI_PREFIX.sub("", value.strip()).lower()
    return result if _DOI.fullmatch(result) and not any(char in result for char in "<>\\\x22") else ""


def _pmid(value: Any) -> str:
    result = str(value) if type(value) is int and 0 < value < 10**12 else value
    if not isinstance(result, str):
        return ""
    result = result.strip()
    return result if _PMID.fullmatch(result) else ""


def _arxiv(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 200:
        return ""
    result = _ARXIV_PREFIX.sub("", value.strip()).removesuffix(".pdf").lower()
    return result if _ARXIV.fullmatch(result) else ""


def _year(row: dict[str, Any]) -> str:
    for field in ("year", "pubYear", "published", "issued", "published-print", "published-online"):
        value = row.get(field)
        if isinstance(value, dict):
            parts = value.get("date-parts")
            value = parts[0][0] if (
                isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]
            ) else None
        if type(value) is int:
            value = str(value) if 1000 <= value <= 2999 else ""
        if isinstance(value, str):
            match = re.match(r"^([12][0-9]{3})(?:$|[-T ])", value.strip())
            if match and _YEAR.fullmatch(match[1]):
                return match[1]
    return ""


def _authors(row: dict[str, Any]) -> list[str]:
    raw = row.get("authors") or row.get("author") or row.get("authorString", "")
    if isinstance(raw, str):
        raw = re.split(r"[;,]", raw[:8192])
    if not isinstance(raw, list):
        return []
    names = []
    for value in raw[:64]:
        if isinstance(value, dict):
            value = _text(value.get("name") or value.get("fullName"), 200) or " ".join(
                piece for piece in (_text(value.get("given"), 96), _text(value.get("family"), 96)) if piece
            )
        name = _text(value, 200)
        if name:
            names.append(name)
    return names


def _prepare(row: dict[str, Any], provider: str = "") -> dict[str, Any]:
    stored_id = row.get("id", "")
    if not isinstance(stored_id, str):
        stored_id = ""
    doi = _doi(row.get("doi")) or _doi(row.get("DOI")) or (_doi(stored_id) if stored_id.startswith("doi:") else "")
    pmid = _pmid(row.get("pmid") or row.get("PMID"))
    if not pmid and stored_id.startswith("pmid:"):
        pmid = _pmid(stored_id[5:])
    if not pmid and row.get("source") == "MED":
        pmid = _pmid(row.get("id"))
    arxiv = _arxiv(row.get("arxiv") or row.get("arxiv_id") or row.get("arxivId"))
    if not arxiv:
        arxiv = _arxiv(stored_id)
    if not arxiv and isinstance(row.get("url"), str) and row["url"].startswith("https://arxiv.org/abs/"):
        arxiv = _arxiv(row["url"])
    sources: set[str] = set()
    supplied_sources = row.get("sources")
    if isinstance(supplied_sources, list):
        sources.update(label for entry in supplied_sources[:16] if (label := _text(entry, 48)))
    if provider:
        sources.add(provider)
    reported = row.get("source")
    if isinstance(reported, str) and reported in ("Europe PMC", "Crossref", "arXiv", "PubMed"):
        sources.add(reported)
    if not sources:
        if "DOI" in row or "container-title" in row:
            sources.add("Crossref")
        elif "pubYear" in row or "authorString" in row or row.get("source") == "MED":
            sources.add("Europe PMC")
        elif arxiv:
            sources.add("arXiv")
        else:
            sources.add("Local")
    return {
        "title": _first_text((row.get("title"), row.get("paper_title")), 600),
        "authors": _authors(row),
        "year": _year(row),
        "venue": _first_text((row.get("venue"), row.get("container-title"), row.get("journalTitle"),
                              row.get("journal"), row.get("journal_ref")), 240),
        "doi": doi,
        "_pmid": pmid,
        "_arxiv": arxiv,
        "sources": sorted(sources)[:16],
    }


def _weight(row: dict[str, Any]) -> tuple[Any, ...]:
    coverage = sum(bool(row[key]) for key in ("title", "authors", "year", "venue", "doi", "_pmid", "_arxiv"))
    return (-coverage, -bool(row["doi"]), _matching(row["title"]),
            json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def _merge(group: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(group, key=_weight)
    result = dict(ordered[0])
    for row in ordered[1:]:
        for key in ("title", "authors", "year", "venue", "doi", "_pmid", "_arxiv"):
            if not result[key]:
                result[key] = row[key]
    result["sources"] = sorted({source for row in ordered for source in row["sources"]})[:16]
    return result


def _tokens(row: dict[str, Any]) -> list[tuple[str, str]]:
    return [(key, row[key]) for key in ("doi", "_pmid", "_arxiv") if row[key]]


def _weak(row: dict[str, Any]) -> tuple[str, str]:
    return _matching(row["title"]), row["year"]


def _first_author(row: dict[str, Any]) -> str:
    return _matching(row["authors"][0]) if row["authors"] else ""


def _finish(row: dict[str, Any]) -> dict[str, Any]:
    doi, pmid, arxiv = row["doi"], row["_pmid"], row["_arxiv"]
    if doi:
        identifier, url = f"doi:{doi}", f"https://doi.org/{quote(doi, safe='/')}"
    elif pmid:
        identifier, url = f"pmid:{pmid}", f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    elif arxiv:
        identifier, url = f"arxiv:{arxiv}", f"https://arxiv.org/abs/{arxiv}"
    else:
        basis = [*_weak(row), _first_author(row)]
        if not all(_weak(row)):
            basis.append(_matching(row["venue"]))
        payload = json.dumps(basis, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        identifier, url = "ref:" + hashlib.sha256(payload).hexdigest(), ""
    authors, year, title, venue = (row[key] for key in ("authors", "year", "title", "venue"))
    citation = ". ".join(value for value in ("; ".join(authors), year, title, venue, url) if value)
    return {
        "id": identifier, "title": title, "authors": authors, "year": year, "venue": venue,
        "doi": doi, "url": url, "sources": row["sources"], "citation": citation,
        **({"pmid": pmid} if doi and pmid else {}),
        **({"arxiv_id": arxiv} if (doi or pmid) and arxiv else {}),
    }


def _normalize(rows: Iterable[dict[str, Any]], provider: str = "") -> list[dict[str, Any]]:
    prepared = [_prepare(row, provider) for row in rows]
    prepared = [row for row in prepared if row["title"] or _tokens(row)]
    owners: dict[tuple[str, str], int] = {}
    parents = list(range(len(prepared)))

    def root(index: int) -> int:
        while index != parents[index]:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for index, row in enumerate(prepared):
        for token in _tokens(row):
            first = owners.setdefault(token, index)
            parents[root(index)] = root(first)
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(prepared):
        groups[root(index)].append(row)

    strong: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    for group in groups.values():
        namespaces = {key: {row[key] for row in group if row[key]} for key in ("doi", "_pmid", "_arxiv")}
        if not any(namespaces.values()):
            weak.extend(group)
        elif any(len(values) > 1 for values in namespaces.values()):
            # An ambiguous bridge may not join distinct identifiers indirectly.
            exact: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for row in group:
                exact[_tokens(row)[0]].append(row)
            strong.extend(_merge(bucket) for bucket in exact.values())
        else:
            strong.append(_merge(group))

    positions: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, row in enumerate(strong):
        key = _weak(row)
        if all(key):
            positions[key].append(index)
    weak_authors: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in weak:
        if author := _first_author(row):
            weak_authors[_weak(row)].add(author)
    attached: dict[int, list[dict[str, Any]]] = defaultdict(list)
    loose: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in weak:
        key = _weak(row)
        author = _first_author(row)
        anchors = positions.get(key, [])
        if len(anchors) == 1:
            anchor_author = _first_author(strong[anchors[0]])
            if (anchor_author and (not author or author == anchor_author)) or (
                not anchor_author and len(weak_authors.get(key, set())) <= 1
            ):
                attached[anchors[0]].append(row)
                continue
        venue = "" if all(key) else _matching(row["venue"])
        loose[(*key, author, venue)].append(row)
    merged = [_merge([row, *attached[index]]) for index, row in enumerate(strong)]
    merged.extend(_merge(bucket) for bucket in loose.values())
    final = [_finish(row) for row in merged]
    return sorted(final, key=lambda row: (_matching(row["title"]), row["year"], row["id"]))


def _decode(data: bytes) -> Any:
    try:
        raw = load_strict_json(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid or excessively nested reference JSON") from exc
    stack = [(raw, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise ValueError("Reference JSON exceeds the nesting limit")
        if isinstance(value, dict):
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return raw


def _extract(raw: Any) -> list[dict[str, Any]]:
    depth = 0
    while isinstance(raw, dict) and depth < 8:
        depth += 1
        for key in ("records", "data", "results", "message", "items", "resultList", "result", "papers", "entries"):
            if key in raw:
                raw = raw[key]
                break
        else:
            if any(key in raw for key in ("title", "doi", "DOI", "pmid", "arxiv_id")):
                raw = [raw]
            break
    if not isinstance(raw, list) or len(raw) > MAX_ROWS or not all(isinstance(row, dict) for row in raw):
        raise ValueError(f"Expected a reference list with at most {MAX_ROWS} record objects")
    return raw


def load_references(path: Path) -> list[dict[str, Any]]:
    """Read a bounded, ordinary local JSON file without following a final symlink."""
    if path.suffix.lower() != ".json":
        raise ValueError("Choose a local reference JSON file")
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("References must be a regular local JSON file")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > FILE_LIMIT:
                raise ValueError("References must be a regular JSON file no larger than 16 MiB")
            data = stream.read(FILE_LIMIT + 1)
    except OSError as exc:
        raise ValueError("Could not read the local reference JSON file") from exc
    if len(data) > FILE_LIMIT:
        raise ValueError("Reference JSON exceeds 16 MiB")
    raw = _decode(data)
    if isinstance(raw, dict) and raw.get("status") == "error":
        raise ValueError("The saved response reports a failed query")
    rows = _extract(raw)
    normalized = _normalize(rows)
    if rows and not normalized:
        raise ValueError("Expected citations with a title or recognized identifier")
    return normalized


def _bounds(query: str, limit: int, offset: int) -> str:
    if not isinstance(query, str) or len(query) > MAX_QUERY:
        raise ValueError(f"Query must be a string of at most {MAX_QUERY} characters")
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ValueError(f"Limit must be an integer from 1 to {MAX_PAGE}")
    if type(offset) is not int or offset < 0:
        raise ValueError("Offset must be a non-negative integer")
    if any(unicodedata.category(ch).startswith("C") for ch in query):
        raise ValueError("Query contains unsupported control characters")
    return " ".join(query.split())


def _page(rows: list[dict[str, Any]], limit: int, offset: int, warnings: list[str]) -> dict[str, Any]:
    return {
        "schema": SCHEMA, "total": len(rows), "offset": offset, "has_more": offset + limit < len(rows),
        "records": rows[offset:offset + limit], "warnings": warnings,
    }


def find_references(
    rows: list[dict[str, Any]], query: str = "", limit: int = 20, offset: int = 0,
) -> dict[str, Any]:
    """Search supplied records only. No disk, network, or workspace access."""
    query = _bounds(query, limit, offset)
    data = _extract(rows)
    wanted = _matching(_doi(query) or query).split()
    normalized = _normalize(data)
    if wanted:
        def matches(row: dict[str, Any]) -> bool:
            text = _matching(" ".join([
                row["id"], row["title"], *row["authors"], row["year"], row["venue"], row["doi"], *row["sources"],
            ]))
            return all(word in text for word in wanted)

        normalized = [row for row in normalized if matches(row)]
    return _page(normalized, limit, offset, [])


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise HTTPError(req.full_url, code, "Bibliographic search redirects are not accepted", headers, fp)


def _request_json(url: str) -> Any:
    parsed = urlsplit(url)
    if f"{parsed.scheme}://{parsed.netloc}{parsed.path}" not in _PROVIDERS.values():
        raise ValueError("Unsupported bibliographic endpoint")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    request = Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json"})
    with opener.open(request, timeout=TIMEOUT) as response:
        data = response.read(RESPONSE_LIMIT + 1)
    if len(data) > RESPONSE_LIMIT:
        raise ValueError("Bibliographic response exceeds 4 MiB")
    return _decode(data)


def _provider_rows(provider: str, query: str, limit: int) -> tuple[str, list[dict[str, Any]]]:
    if provider == "crossref":
        params: dict[str, str | int] = {
            "query.bibliographic": query, "rows": limit, "select": "DOI,title,author,issued,container-title",
        }
        label = "Crossref"
    else:
        params = {"query": query, "format": "json", "pageSize": limit}
        label = "Europe PMC"
    raw = _request_json(f"{_PROVIDERS[provider]}?{urlencode(params)}")
    wrapper, key = ("message", "items") if provider == "crossref" else ("resultList", "result")
    container = raw.get(wrapper) if isinstance(raw, dict) else None
    if not (isinstance(container, dict) and isinstance(container.get(key), list)):
        raise TypeError("Unexpected provider response shape")
    return label, _extract(container[key])[:limit]


def search_online(query: str, provider: str = "both", limit: int = 20) -> dict[str, Any]:
    """Explicit public metadata lookup; sends only the supplied query and page size."""
    query = _bounds(query, limit, 0)
    if not isinstance(provider, str) or (provider != "both" and provider not in _PROVIDERS):
        raise ValueError("Provider must be crossref, europepmc or both")
    if not query:
        raise ValueError("A non-empty public bibliographic query is required")
    selected = tuple(_PROVIDERS) if provider == "both" else (provider,)
    warnings: list[str] = []
    gathered: list[dict[str, Any]] = []
    successes = 0
    ranks: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        tasks = {name: pool.submit(_provider_rows, name, query, limit) for name in selected}
        for name, pending in tasks.items():
            try:
                label, rows = pending.result()
                for position, row in enumerate(rows):
                    clean = dict(row)
                    clean["sources"] = [label]
                    if name == "europepmc" and clean.get("source") == "MED":
                        clean["pmid"] = clean.get("pmid") or clean.get("id")
                    prepared = _prepare(clean)
                    if prepared["title"] or _tokens(prepared):
                        identifier = _finish(prepared)["id"]
                        ranks[identifier] = min(position, ranks.get(identifier, position))
                        gathered.append(clean)
                successes += 1
            except (OSError, ValueError, TypeError, HTTPException):
                warnings.append(f"{name}: bibliographic results unavailable")
    if successes == 0:
        raise ValueError("All selected bibliographic providers failed")
    # Preserve provider relevance at the page boundary. A title or DOI match
    # and an independent second source are better tie breakers than the alphabet.
    normalized = _normalize(gathered)
    needle = _matching(_doi(query) or query)
    normalized.sort(key=lambda row: (
        not (needle == row["doi"] or needle in _matching(row["title"])),
        ranks.get(row["id"], limit), -len(row["sources"]),
    ))
    return _page(normalized, limit, 0, warnings)
