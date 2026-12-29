"""Validate the static Pages source or an isolated public payload without network access."""

import argparse
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
from urllib.parse import unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET


ORIGIN = "https://orthic-labs.github.io"
LOCALES = {"en": "/", "es": "/es/", "ja": "/ja/", "ko": "/ko/", "zh-Hans": "/zh-hans/"}
ALTERNATES = {lang: ORIGIN + url for lang, url in LOCALES.items()}
ALTERNATES["x-default"] = ALTERNATES["en"]
PAGES = {("index.html" if url == "/" else url.strip("/") + "/index.html"): lang
         for lang, url in LOCALES.items()}
PUBLIC_FILES = frozenset((*PAGES, ".nojekyll", "assets/site.css", "robots.txt", "sitemap.xml"))
SITEMAP = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
XHTML = "{http://www.w3.org/1999/xhtml}"


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.langs = []
        self.canonicals = []
        self.alternates = []
        self.ids = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.langs.append(attrs.get("lang"))
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a" and "name" in attrs:
            self.ids.append(attrs["name"])
        if tag == "link":
            rel = (attrs.get("rel") or "").lower().split()
            if "canonical" in rel:
                self.canonicals.append(attrs.get("href"))
            if "alternate" in rel and "hreflang" in attrs:
                self.alternates.append((attrs["hreflang"], attrs.get("href")))
        for key in ("href", "src", "poster"):
            if key in attrs:
                self.links.append(attrs[key])
        if "srcset" in attrs:
            # This site uses ordinary URL candidates, without data URLs.
            self.links.extend(part.strip().split()[0] for part in attrs["srcset"].split(",") if part.strip())

    handle_startendtag = handle_starttag


def check_site(root, public=False):
    root = Path(root)
    errors = []
    pages = {}
    contents = {}
    for name in sorted(PUBLIC_FILES):
        file = root / name
        if any((root / part).is_symlink() for part in [Path(name), *Path(name).parents]):
            errors.append(f"{name}: symlink is not a public file")
        elif not file.is_file():
            errors.append(f"{name}: missing public file")
        else:
            try:
                contents[name] = file.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                errors.append(f"{name}: {error}")

    if public and root.is_dir():
        allowed_dirs = {str(parent) for name in PUBLIC_FILES for parent in PurePosixPath(name).parents
                        if str(parent) != "."}
        for file in sorted(root.rglob("*")):
            name = file.relative_to(root).as_posix()
            if file.is_symlink() or (name not in PUBLIC_FILES and not (file.is_dir() and name in allowed_dirs)):
                errors.append(f"{name}: unexpected public payload entry")

    def alternates(label, pairs):
        if len(pairs) != len(ALTERNATES) or dict(pairs) != ALTERNATES:
            errors.append(f"{label}: hreflang alternates must match all locales and x-default")

    for name, lang in PAGES.items():
        if name not in contents:
            continue
        page = Page()
        page.feed(contents[name])
        page.close()
        pages[name] = page
        if page.langs != [lang]:
            errors.append(f"{name}: expected html lang {lang}")
        if page.canonicals != [ALTERNATES[lang]]:
            errors.append(f"{name}: incorrect canonical")
        alternates(name, page.alternates)
        for anchor, count in Counter(page.ids).items():
            if count > 1:
                errors.append(f"{name}: duplicate anchor {anchor}")

    def check_link(name, base, link):
        if link is None or not link.strip():
            errors.append(f"{name}: empty URL")
            return
        try:
            url = urlsplit(urljoin(base, link))
            if url.scheme not in ("http", "https") or url.hostname != "orthic-labs.github.io":
                return
            if url.scheme != "https" or url.netloc != "orthic-labs.github.io":
                errors.append(f"{name}: invalid local origin {link}")
                return
            target = unquote(url.path).lstrip("/")
            if not target or target.endswith("/"):
                target += "index.html"
            elif target not in PUBLIC_FILES and target + "/index.html" in PUBLIC_FILES:
                target += "/index.html"
            if target not in PUBLIC_FILES or target not in contents:
                errors.append(f"{name}: missing local target {link}")
            elif url.fragment and (target not in pages or unquote(url.fragment) not in pages[target].ids):
                errors.append(f"{name}: missing anchor {link}")
        except ValueError:
            errors.append(f"{name}: invalid URL {link}")

    for name, page in pages.items():
        for link in page.links:
            check_link(name, ALTERNATES[PAGES[name]], link)
    css = contents.get("assets/site.css", "")
    for match in re.finditer(r"""url\(\s*['"]?([^)'"]+)['"]?\s*\)|@import\s+['"]([^'"]+)['"]""", css, re.I):
        check_link("assets/site.css", ORIGIN + "/assets/site.css", (match[1] or match[2]).strip())

    if "sitemap.xml" in contents:
        try:
            xml = ET.fromstring(contents["sitemap.xml"])
            if xml.tag != SITEMAP + "urlset":
                errors.append("sitemap.xml: expected urlset")
            urls = xml.findall(SITEMAP + "url")
            locations = [item.findtext(SITEMAP + "loc") for item in urls]
            if Counter(locations) != Counter(ALTERNATES[lang] for lang in LOCALES):
                errors.append("sitemap.xml: locations must match all locales exactly once")
            for item in urls:
                pairs = [(link.get("hreflang"), link.get("href"))
                         for link in item.findall(XHTML + "link") if link.get("rel") == "alternate"]
                alternates(f"sitemap.xml {item.findtext(SITEMAP + 'loc')}", pairs)
        except ET.ParseError as error:
            errors.append(f"sitemap.xml: {error}")
    if "robots.txt" in contents:
        sitemaps = re.findall(r"(?im)^\s*Sitemap:\s*(\S+)\s*$", contents["robots.txt"])
        if sitemaps != [ORIGIN + "/sitemap.xml"]:
            errors.append("robots.txt: expected canonical sitemap")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--public", action="store_true", help="require exactly the public files")
    args = parser.parse_args()
    errors = check_site(args.root, public=args.public)
    if errors:
        print("\n".join(errors))
        return 1
    print("Pages validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
