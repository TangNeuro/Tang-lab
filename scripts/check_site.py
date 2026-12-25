
"""
Tang Lab Website Quality Checker

Run from the project root:
    python scripts/check_site.py
"""

from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit
import json
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "https://tangneurolab.org/"

PAGES = [
    "index.html",
    "research.html",
    "people.html",
    "publications.html",
    "news.html",
]

JSON_FILES = [
    "data/people.json",
    "data/news.json",
]

errors = []
warnings = []
passed = []


def report_ok(message):
    passed.append(message)
    print(f"[PASS] {message}")


def report_error(message):
    errors.append(message)
    print(f"[ERROR] {message}")


def report_warning(message):
    warnings.append(message)
    print(f"[WARNING] {message}")


def check_json():
    print("\n1. JSON validation")

    for relative in JSON_FILES:
        path = ROOT / relative

        if not path.is_file():
            report_error(f"Missing JSON file: {relative}")
            continue

        try:
            json.loads(path.read_text(encoding="utf-8"))
            report_ok(f"Valid JSON: {relative}")
        except json.JSONDecodeError as exc:
            report_error(
                f"Invalid JSON: {relative}, "
                f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
            )


def check_images_in_json():
    print("\n2. Image paths in JSON")

    path = ROOT / "data/people.json"

    if not path.is_file():
        return

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        report_warning("Skipped people.json image check due to invalid JSON")
        return

    records = [data.get("lead", {})]
    records.extend(data.get("members", []))

    for record in records:
        image = record.get("image")

        if not image:
            continue

        relative = image.get("path", "")

        if not relative:
            report_error(
                f"Image path missing for {record.get('name', 'Unknown member')}"
            )
            continue

        if not relative.startswith("images/"):
            report_error(f"Image outside images/: {relative}")
            continue

        image_path = ROOT / relative

        if image_path.is_file():
            report_ok(f"Image exists: {relative}")
        else:
            report_error(f"Image not found: {relative}")


class PageParser(HTMLParser):

    def __init__(self):
        super().__init__()
        self.links = []
        self.images = []
        self.canonical = []
        self.title_found = False
        self.lang_found = False
        self.main_found = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == "a":
            href = attrs.get("href")
            if href:
                self.links.append(href)

        if tag == "img":
            self.images.append({
                "src": attrs.get("src", ""),
                "alt": attrs.get("alt")
            })

        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical.append(attrs.get("href", ""))

        if tag == "title":
            self.title_found = True

        if tag == "html" and attrs.get("lang"):
            self.lang_found = True

        if tag == "main":
            self.main_found = True


def check_pages():
    print("\n3. HTML page validation")

    for page in PAGES:
        path = ROOT / page

        if not path.is_file():
            report_error(f"Missing page: {page}")
            continue

        source = path.read_text(encoding="utf-8")
        parser = PageParser()
        parser.feed(source)

        if parser.title_found:
            report_ok(f"Page title exists: {page}")
        else:
            report_error(f"Missing title: {page}")

        if parser.lang_found:
            report_ok(f"Language attribute exists: {page}")
        else:
            report_warning(f"Missing HTML language: {page}")

        if parser.main_found:
            report_ok(f"Main element exists: {page}")
        else:
            report_warning(f"Missing main element: {page}")

        if parser.canonical:
            for canonical in parser.canonical:
                if canonical.startswith(BASE_URL):
                    report_ok(f"Canonical URL: {page}")
                else:
                    report_error(
                        f"Incorrect canonical URL in {page}: {canonical}"
                    )
        else:
            report_error(f"Missing canonical URL: {page}")

        check_page_images(page, parser.images)
        check_internal_links(page, parser.links)


def check_page_images(page, images):
    for image in images:

        src = image["src"]
        alt = image["alt"]

        if not src:
            report_error(f"Image without src in {page}")
            continue

        if not alt:
            report_warning(f"Image missing alt text in {page}: {src}")

        if src.startswith(("http://", "https://", "data:")):
            continue

        parsed = urlsplit(src)

        if parsed.path:
            image_path = ROOT / parsed.path.lstrip("/")

            if image_path.is_file():
                report_ok(f"Image exists in {page}: {src}")
            else:
                report_error(f"Broken image in {page}: {src}")


def check_internal_links(page, links):
    for href in links:

        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue

        parsed = urlsplit(href)

        if parsed.scheme in ("http", "https"):
            if parsed.netloc != "tangneurolab.org":
                continue
            target = parsed.path.lstrip("/")
        elif parsed.netloc:
            continue
        else:
            target = parsed.path

        if not target:
            target = "index.html"

        target_path = ROOT / target

        if target_path.is_file():
            report_ok(f"Internal link exists: {page} -> {target}")
        else:
            report_error(f"Broken internal link: {page} -> {href}")


def check_navigation():
    print("\n4. Navigation validation")

    expected_pages = [
        "index.html",
        "research.html",
        "people.html",
        "publications.html",
        "news.html",
    ]

    for page in expected_pages:
        path = ROOT / page

        if not path.is_file():
            continue

        source = path.read_text(encoding="utf-8")

        for target in expected_pages:
            pattern = rf'href=["\']{re.escape(target)}["\']'

            if re.search(pattern, source):
                report_ok(f"Navigation: {page} -> {target}")
            else:
                report_error(
                    f"Navigation missing in {page}: {target}"
                )

        if 'href="lab-life.html"' in source:
            report_warning(
                f"Unexpected separate Lab Life navigation in {page}"
            )


def check_duplicate_ids():
    print("\n5. Duplicate HTML ID validation")

    class IDParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            element_id = attrs.get("id")

            if element_id:
                self.ids.append(element_id)

    for page in PAGES:
        path = ROOT / page

        if not path.is_file():
            continue

        parser = IDParser()
        parser.feed(path.read_text(encoding="utf-8"))

        seen = set()
        duplicates = set()

        for element_id in parser.ids:
            if element_id in seen:
                duplicates.add(element_id)
            seen.add(element_id)

        if duplicates:
            report_error(
                f"Duplicate IDs in {page}: {', '.join(sorted(duplicates))}"
            )
        else:
            report_ok(f"No duplicate IDs: {page}")

def check_preview_sync():
    print("\n6. Preview synchronization")

    preview = ROOT / "content-preview"

    if not preview.is_dir():
        report_warning("content-preview/ does not exist")
        return

    for page in ["people.html", "news.html", "index.html"]:
        generated = preview / page
        published = ROOT / page

        if not generated.is_file() or not published.is_file():
            report_warning(f"Cannot compare preview: {page}")
            continue

        preview_text = generated.read_text(encoding="utf-8")
        published_text = published.read_text(encoding="utf-8")

        if preview_text == published_text:
            report_ok(f"Preview matches published source: {page}")
        else:
            report_warning(
                f"Preview differs from published source: {page}"
            )

def check_sitemap():
    print("\n7. Sitemap validation")

    path = ROOT / "sitemap.xml"

    if not path.is_file():
        report_error("sitemap.xml not found")
        return

    content = path.read_text(encoding="utf-8")

    for page in PAGES:
        expected = BASE_URL + page if page != "index.html" else BASE_URL

        if expected in content:
            report_ok(f"Sitemap includes: {expected}")
        else:
            report_error(f"Sitemap missing: {expected}")

    if "tangneuro.github.io" in content:
        report_error("Sitemap still contains old domain")


def main():
    print("=" * 55)
    print("TANG LAB WEBSITE QUALITY CHECK")
    print("=" * 55)

    check_json()
    check_images_in_json()
    check_pages()
    check_navigation()
    check_duplicate_ids()
    check_preview_sync()
    check_sitemap()

    print("\n" + "=" * 55)
    print("CHECK SUMMARY")
    print("=" * 55)

    print(f"Passed:   {len(passed)}")
    print(f"Warnings: {len(warnings)}")
    print(f"Errors:   {len(errors)}")

    if errors:
        print("\nPlease fix the errors before publishing.")
        return 1

    print("\nNo blocking errors found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
