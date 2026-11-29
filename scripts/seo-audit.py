#!/usr/bin/env python3
"""Read-only SEO and content-quality audit for Kayhan's static site."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET
import json
import re
import sys

ROOT = Path(".")
BASE = "https://chitaseee.github.io/Cosmology/"
BASE_PATH = "/Cosmology/"
SITEMAP = ROOT / "sitemap.xml"


class SEOParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.in_title = False
        self.description = ""
        self.canonical = ""
        self.robots = ""
        self.lang = ""
        self.h1_count = 0
        self.jsonld_count = 0
        self.jsonld_errors = 0
        self.in_jsonld = False
        self.jsonld_parts = []
        self.hreflangs = set()
        self.placeholder_links = []
        self.internal_links = []
        self.images = 0
        self.images_missing_alt = 0
        self.content_depth = 0
        self.skip_depth = 0
        self.content_parts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.h1_count += 1
        elif tag == "meta":
            name = a.get("name", "").lower()
            if name == "description":
                self.description = a.get("content", "").strip()
            elif name == "robots":
                self.robots = a.get("content", "").lower()
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel:
                self.canonical = a.get("href", "").strip()
            if a.get("hreflang"):
                self.hreflangs.add(a["hreflang"].lower().strip())
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self.in_jsonld = True
            self.jsonld_parts = []
        elif tag == "img":
            self.images += 1
            if "alt" not in a or not a.get("alt", "").strip():
                self.images_missing_alt += 1
        elif tag == "a":
            href = a.get("href", "").strip()
            if href.lower() in {"undefined", "null", "javascript:void(0)"}:
                self.placeholder_links.append(href)
            elif href:
                self.internal_links.append(href)

        if tag in {"main", "article"}:
            self.content_depth += 1
        if tag in {"nav", "footer", "script", "style", "noscript", "svg"}:
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "script" and self.in_jsonld:
            self.in_jsonld = False
            raw = "".join(self.jsonld_parts).strip()
            if raw:
                self.jsonld_count += 1
                try:
                    json.loads(raw)
                except (ValueError, TypeError):
                    self.jsonld_errors += 1
        if tag in {"main", "article"} and self.content_depth:
            self.content_depth -= 1
        if tag in {"nav", "footer", "script", "style", "noscript", "svg"} and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        if self.in_jsonld:
            self.jsonld_parts.append(data)
        if self.content_depth and not self.skip_depth:
            self.content_parts.append(data)

    @property
    def title(self):
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    @property
    def content_words(self):
        text = re.sub(r"\s+", " ", " ".join(self.content_parts)).strip()
        return len(re.findall(r"\b[\w\u0600-\u06FF]+\b", text, re.UNICODE))


def page_url_for(path, canonical):
    if canonical:
        return canonical
    relative = path.as_posix()
    if relative == "index.html":
        return BASE
    if relative.endswith("/index.html"):
        return BASE + relative[:-len("index.html")]
    return BASE + relative


def local_target_from_href(page_url, href):
    if not href or href.startswith("#"):
        return None
    absolute = urljoin(page_url, href)
    parsed = urlparse(absolute)
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.netloc != "chitaseee.github.io" or not parsed.path.startswith(BASE_PATH):
        return None
    rel = parsed.path[len(BASE_PATH):].lstrip("/")
    if not rel or parsed.path.endswith("/"):
        return ROOT / rel / "index.html" if rel else ROOT / "index.html"
    target = ROOT / rel
    if target.suffix == "":
        target = target / "index.html"
    return target


pages = sorted(p for p in ROOT.rglob("*.html")
               if ".git" not in p.parts and "node_modules" not in p.parts)
issues = Counter()
titles = Counter()
canonicals = Counter()
sitemap_urls = []
structured_data_blocks = 0
records = []
warnings = []

for path in pages:
    parser = SEOParser()
    try:
        parser.feed(path.read_text(encoding="utf-8"))
    except Exception as exc:
        issues["unreadable_html"] += 1
        warnings.append(f"WARN {path}: could not parse HTML ({exc})")
        continue

    structured_data_blocks += parser.jsonld_count
    is_noindex = "noindex" in parser.robots
    page_url = page_url_for(path, parser.canonical)
    records.append((path, parser, page_url))

    if not parser.title:
        issues["missing_title"] += 1
        warnings.append(f"WARN {path}: missing <title>")
    else:
        titles[parser.title] += 1
        if len(parser.title) > 70:
            issues["long_title"] += 1
            warnings.append(f"WARN {path}: title is {len(parser.title)} characters")
        elif len(parser.title) < 20 and not is_noindex:
            issues["short_title"] += 1
            warnings.append(f"WARN {path}: title is unusually short ({len(parser.title)} characters)")

    if not parser.description and not is_noindex:
        issues["missing_description"] += 1
        warnings.append(f"WARN {path}: missing meta description")
    elif parser.description and (len(parser.description) < 60 or len(parser.description) > 180):
        issues["description_length"] += 1
        warnings.append(f"WARN {path}: description length is {len(parser.description)}")

    if not parser.canonical and not is_noindex:
        issues["missing_canonical"] += 1
        warnings.append(f"WARN {path}: missing canonical URL")
    elif parser.canonical:
        canonicals[parser.canonical] += 1
        if not parser.canonical.startswith(BASE):
            issues["canonical_outside_site"] += 1
            warnings.append(f"WARN {path}: canonical is outside the configured site: {parser.canonical}")

    if not parser.lang:
        issues["missing_language"] += 1
        warnings.append(f"WARN {path}: missing html lang attribute")
    if parser.h1_count != 1 and not is_noindex:
        issues["h1_count"] += 1
        warnings.append(f"WARN {path}: expected one H1, found {parser.h1_count}")

    if parser.placeholder_links:
        issues["placeholder_links"] += len(parser.placeholder_links)
        warnings.append(f"WARN {path}: placeholder link(s): {', '.join(parser.placeholder_links)}")

    if parser.images_missing_alt:
        issues["images_missing_alt"] += parser.images_missing_alt
        warnings.append(f"WARN {path}: {parser.images_missing_alt} image(s) missing useful alt text")

    if parser.content_words < 300 and not is_noindex:
        issues["thin_content_pages"] += 1
        warnings.append(f"WARN {path}: only {parser.content_words} words detected in main/article content")

    if not is_noindex and path.parts and path.parts[0] in {"fa", "en"}:
        missing = {"fa", "en"} - parser.hreflangs
        if missing:
            issues["missing_language_alternates"] += 1
            warnings.append(f"WARN {path}: missing hreflang alternate(s): {', '.join(sorted(missing))}")

    if parser.jsonld_errors:
        issues["invalid_jsonld"] += parser.jsonld_errors
        warnings.append(f"WARN {path}: invalid JSON-LD block(s): {parser.jsonld_errors}")

    for href in parser.internal_links:
        target = local_target_from_href(page_url, href)
        if target is not None and not target.is_file():
            issues["broken_internal_links"] += 1
            warnings.append(f"WARN {path}: internal link target does not exist: {href}")

for title, count in titles.items():
    if count > 1:
        issues["duplicate_titles"] += count - 1
        warnings.append(f"WARN duplicate title ({count} pages): {title}")
for canonical, count in canonicals.items():
    if count > 1:
        issues["duplicate_canonicals"] += count - 1
        warnings.append(f"WARN duplicate canonical ({count} pages): {canonical}")

if SITEMAP.exists():
    try:
        tree = ET.parse(SITEMAP)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        sitemap_urls = [n.text.strip() for n in tree.findall(".//sm:loc", ns) if n.text]
        if len(sitemap_urls) != len(set(sitemap_urls)):
            issues["duplicate_sitemap_urls"] += len(sitemap_urls) - len(set(sitemap_urls))
            warnings.append("WARN sitemap.xml contains duplicate URLs")
        for url in sitemap_urls:
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != "chitaseee.github.io" or not parsed.path.startswith(BASE_PATH):
                issues["invalid_sitemap_host"] += 1
                warnings.append(f"WARN sitemap URL has unexpected host or path: {url}")
                continue
            relative = parsed.path[len(BASE_PATH):].strip("/")
            target = ROOT / relative / "index.html" if relative else ROOT / "index.html"
            if not target.is_file():
                issues["missing_sitemap_page"] += 1
                warnings.append(f"WARN sitemap URL has no local page: {url}")
            if parsed.query or parsed.fragment:
                issues["sitemap_query_or_fragment"] += 1
                warnings.append(f"WARN sitemap URL contains query or fragment: {url}")
    except (ET.ParseError, OSError) as exc:
        issues["invalid_sitemap"] += 1
        warnings.append(f"WARN sitemap.xml could not be parsed: {exc}")
else:
    issues["missing_sitemap"] += 1
    warnings.append("WARN sitemap.xml is missing")

print("\nKayhan SEO and content audit")
print(f"HTML pages checked: {len(pages)}")
print(f"URLs in sitemap: {len(sitemap_urls)}")
print(f"Structured data blocks parsed: {structured_data_blocks}")
print(f"Images checked: {sum(p.images for _, p, _ in records)}")
print(f"Pages with thin content (<300 words): {issues['thin_content_pages']}")
if issues:
    print("Findings (warnings; deployment is not blocked):")
    for name, count in sorted(issues.items()):
        print(f"  {name}: {count}")
    print("\nDetailed warnings (first 120):")
    for warning in warnings[:120]:
        print(warning)
else:
    print("No issues detected by these automated checks.")

# In strict mode, fail the published build only for broken or missing essentials.
# Editorial quality signals (e.g. thin content) remain visible warnings for planned work.
if "--strict" in sys.argv:
    blocking = {
        "unreadable_html", "missing_title", "missing_canonical",
        "canonical_outside_site", "placeholder_links", "invalid_jsonld",
        "broken_internal_links", "duplicate_canonicals", "invalid_sitemap",
        "missing_sitemap", "missing_sitemap_page", "duplicate_sitemap_urls",
        "invalid_sitemap_host",
    }
    failures = {name: issues[name] for name in blocking if issues[name]}
    if failures:
        print("\nSTRICT AUDIT FAILED: blocking SEO integrity issues remain.")
        for name, count in sorted(failures.items()):
            print(f"  {name}: {count}")
        raise SystemExit(1)
    print("\nSTRICT AUDIT PASSED: no blocking SEO integrity issues.")
