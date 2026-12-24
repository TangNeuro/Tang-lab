"""Update Tang Lab's five page titles, descriptions and canonical URLs.
Run from the repository: py -3 scripts/update_seo.py
Only the <head> of each page is edited. No dependencies or network access.
"""
from pathlib import Path
import re
from html import escape

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://tangneurolab.org/'
PAGES = {
    'index.html': (
        'Tang Lab | Xiaorong Tang | Neuroscience & Brain Recovery',
        'Led by Xiaorong Tang at Guangzhou University of Chinese Medicine, Tang Lab studies neural circuits, astrocytes, neuromodulation and brain recovery.'),
    'research.html': (
        'Research | Neural Circuits, Astrocytes & Brain Recovery | Tang Lab',
        'Explore Tang Lab research on neural circuits, astrocyte biology, ischemic stroke, sensorimotor function and therapeutic neuromodulation.'),
    'people.html': (
        'Xiaorong Tang, PhD & Team | Tang Lab',
        'Meet Xiaorong Tang, Associate Researcher at Guangzhou University of Chinese Medicine, and learn about the research and training at Tang Lab.'),
    'publications.html': (
        'Selected Publications | Xiaorong Tang | Tang Lab',
        'Selected publications by Xiaorong Tang and collaborators in experimental neuroscience, human neurophysiology, clinical research and evidence synthesis.'),
        'news.html': (
        'News & Lab Life | Tang Lab',
        'Research updates, academic exchanges, journal club activities and everyday life at Tang Lab.'),
}

HEAD = re.compile(r'<head\b[^>]*>.*?</head\s*>', re.I | re.S)
TITLE = re.compile(r'<title\b[^>]*>.*?</title\s*>', re.I | re.S)
DESC = re.compile(r'<meta\b(?=[^>]*\bname\s*=\s*[\'\"]description[\'\"])[^>]*>', re.I)
CANON = re.compile(r'<link\b(?=[^>]*\brel\s*=\s*[\'\"]canonical[\'\"])[^>]*>', re.I)


def url(name):
    return BASE if name == 'index.html' else BASE + name


def update(text, name):
    matches = list(HEAD.finditer(text))
    if len(matches) != 1:
        raise ValueError(f'{name}: expected exactly one head; inspect before editing.')
    match = matches[0]
    head = match.group()
    title, desc = PAGES[name]
    for pattern, replacement in (
        (TITLE, f'<title>{escape(title)}</title>'),
        (DESC, f'<meta name="description" content="{escape(desc, quote=True)}">'),
    ):
        if len(pattern.findall(head)) != 1:
            raise ValueError(f'{name}: expected exactly one title and description; inspect before editing.')
        head = pattern.sub(lambda _: replacement, head)
    canonical = f'<link rel="canonical" href="{url(name)}">'
    count = len(CANON.findall(head))
    if count > 1:
        raise ValueError(f'{name}: multiple canonical tags; inspect before editing.')
    if count == 1:
        head = CANON.sub(lambda _: canonical, head)
    else:
        newline = '\r\n' if '\r\n' in head else '\n'
        head = TITLE.sub(lambda m: m.group() + newline + '    ' + canonical, head)
    return text[:match.start()] + head + text[match.end():]


def sitemap():
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + ''.join(f'  <url><loc>{url(name)}</loc></url>\n' for name in PAGES)
            + '</urlset>\n')


def main():
    # Validate every file before writing anything. Preserve all non-head bytes.
    changes = []
    for name in PAGES:
        path = ROOT / name
        old = path.read_bytes()
        new = update(old.decode('utf-8'), name).encode('utf-8')
        changes.append((path, old, new))
    path = ROOT / 'sitemap.xml'
    changes.append((path, path.read_bytes() if path.exists() else b'', sitemap().encode('utf-8')))
    for path, old, new in changes:
        if old != new:
            path.write_bytes(new)
            print('Updated:', path.name)
        else:
            print('Already current:', path.name)
    print('Review the changes in GitHub Desktop before publishing.')


if __name__ == '__main__':
    main()
