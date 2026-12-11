"""Generate a review-only Publications draft from verified metadata and new Crossref DOI entries."""
from collections import defaultdict
from datetime import date as calendar_date
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
import json
import re
import shutil
import time

ROOT = Path(__file__).resolve().parents[1]
START = '<section class="publication-list" aria-label="Selected publications">'
NOTE = '<p class="publication-note">'


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def text(value):
    """Discard publisher-supplied markup before inserting into HTML."""
    parser = TextExtractor()
    parser.feed(str(value or ''))
    return ' '.join(unescape(''.join(parser.parts)).split())


def doi_key(value):
    return re.sub(r'^https?://(?:dx\.)?doi\.org/', '', str(value).strip(), flags=re.I).lower()


def load_entries(path):
    entries = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('publications.json must be a nonempty JSON list')
    seen = set()
    for entry in entries:
        doi = doi_key(entry.get('doi', ''))
        verified = entry.get('verified_metadata')
        if doi:
            if not re.fullmatch(r'10\.\d{4,9}/\S+', doi):
                raise ValueError(f'Invalid DOI: {doi}')
            key = doi
        elif isinstance(verified, dict) and verified.get('title') and verified.get('source_url'):
            key = 'manual:' + str(verified['title']).strip().casefold()
        else:
            raise ValueError('Every entry needs a DOI or verified metadata with a source link')
        if key in seen:
            raise ValueError(f'Duplicate publication: {key}')
        seen.add(key)
        entry['doi'] = doi
        if entry.get('pmid') and not re.fullmatch(r'\d+', str(entry['pmid'])):
            raise ValueError(f'Invalid PubMed ID for {key}')
    return entries


def fetch_crossref(doi):
    url = 'https://api.crossref.org/works/' + quote(doi, safe='/')
    request = Request(url, headers={
        'Accept': 'application/json',
        'User-Agent': 'TangLabPublicationsPreview/1.0 (https://github.com/TangNeuro/Tang-lab)',
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=25) as response:
                return json.load(response)['message']
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f'Crossref HTTP {exc.code}: {doi}') from exc
            retry = exc.headers.get('Retry-After', '')
            time.sleep(min(60, int(retry)) if retry.isdigit() else 2 ** (attempt + 1))
        except (URLError, TimeoutError) as exc:
            if attempt == 2:
                raise RuntimeError(f'Crossref request failed: {doi}') from exc
            time.sleep(2 ** (attempt + 1))


def first_text(values):
    return text(values[0]) if values else ''


def normalize(entry, item):
    doi = entry['doi']
    if doi_key(item.get('DOI', '')) != doi:
        raise ValueError(f'Crossref returned a different DOI for {doi}')
    title = first_text(item.get('title'))
    journal = first_text(item.get('container-title'))
    # Published year (not the year embedded in the DOI).
    date = None
    for field in ('published', 'issued', 'published-print', 'published-online'):
        parts = item.get(field, {}).get('date-parts', [[]])[0]
        if parts and isinstance(parts[0], int):
            date = (parts + [0, 0])[:3]
            break
    authors = []
    for author in item.get('author', []):
        name = text(author.get('name')) or text(' '.join(filter(None, [author.get('given'), author.get('family')])))
        if not name:
            raise ValueError(f'Empty author name: {doi}')
        authors.append(name)
    if not title or not journal or not date or not authors:
        raise ValueError(f'Missing required title, journal, publication year or authors: {doi}')
    # Preserve support for the corrections introduced in Lesson 10.1.
    overrides = entry.get('author_name_overrides', {})
    authors = [text(overrides.get(name, name)) for name in authors]
    for name in entry.get('additional_authors', []):
        name = text(name)
        if name and name not in authors:
            authors.append(name)
    online = item.get('published-online', {}).get('date-parts', [[]])[0]
    # An incomplete online date cannot establish an exact online publication date.
    online_date = earlier_online_date(online, date) if len(online) == 3 else None
    return {
        'doi': doi, 'title': title, 'authors': authors, 'journal': journal,
        'online_date': online_date,
        'date': date, 'volume': text(item.get('volume')), 'issue': text(item.get('issue')),
        'pages': text(item.get('page') or item.get('article-number')),
        'topic': text(entry.get('topic')), 'pmid': str(entry.get('pmid') or ''),
    }


def checked_url(value):
    if not value:
        return ''
    value = str(value).strip()
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError(f'Expected a public HTTPS source URL: {value}')
    return value


def earlier_online_date(value, citation_date):
    """Only use an exact, valid online date when it precedes the citation year."""
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 3 or not all(type(x) is int for x in value):
        raise ValueError('Online publication date must contain three integers')
    calendar_date(*value)
    return value if value[0] < citation_date[0] else None


def reviewed_record(entry):
    """Keep manually verified records stable; only new DOI-only entries require Crossref."""
    item = entry['verified_metadata']
    date = item.get('date')
    if (not isinstance(date, list) or len(date) != 3 or
            not all(type(x) is int for x in date) or
            not (1900 <= date[0] <= 2100 and 0 <= date[1] <= 12 and 0 <= date[2] <= 31)):
        raise ValueError(f'Invalid reviewed date: {entry.get("doi")}')
    raw_authors = item.get('authors')
    if not isinstance(raw_authors, list) or not all(isinstance(x, str) for x in raw_authors):
        raise ValueError('Reviewed authors must be a list of strings')
    authors = [text(x) for x in raw_authors]
    title, journal = text(item.get('title')), text(item.get('journal'))
    source_url = checked_url(item.get('source_url'))
    if not title or not journal or not authors or not all(authors) or not source_url:
        raise ValueError(f'Incomplete reviewed record: {entry.get("doi")}')
    return {
        'doi': entry['doi'], 'pmid': str(entry.get('pmid') or ''),
        'topic': text(entry.get('topic')), 'title': title, 'journal': journal,
        'authors': authors, 'date': date, 'volume': text(item.get('volume')),
        'issue': text(item.get('issue')), 'pages': text(item.get('pages')),
        'source_url': source_url, 'language': text(item.get('language')),
        'note': text(item.get('note')),
        'online_date': earlier_online_date(item.get('online_date'), date),
        'correction_url': checked_url(item.get('correction_url')),
    }


def bold_name(name):
    # Exact normalized matches only; do not guess author identity from initials.
    normalized = re.sub(r'[\s-]+', '', name).casefold()
    return f'<strong>{escape(name)}</strong>' if normalized in ('xiaorongtang', 'tangxiaorong', '\u6c64\u5c0f\u8363') else escape(name)


def article(record):
    e = escape
    doi = record.get('doi', '')
    link = ('https://doi.org/' + quote(doi, safe='/')) if doi else record.get('source_url', '')
    year = record['date'][0]
    locator = str(year)
    if record['volume']:
        locator += ';' + record['volume']
    if record['issue']:
        locator += ('(' + record['issue'] + ')') if record['volume'] else ';(' + record['issue'] + ')'
    if record['pages']:
        locator += ':' + record['pages']
    online_date = record.get('online_date')
    online_note = ''
    if online_date:
        online = calendar_date(*online_date)
        online_note = ' Published online: ' + str(online.day) + online.strftime(' %B %Y') + '.'
    authors = ', '.join(bold_name(name) for name in record['authors'])
    lines = ['                    <article class="publication-item">']
    if record['topic']:
        lines.append(f'                        <p class="publication-topic">{e(record["topic"])}</p>')
    lines += [
        f'                        <h3 class="publication-title"><a href="{e(link)}">{e(record["title"])}</a></h3>',
        f'                        <p class="publication-authors">{authors}.</p>',
        f'                        <p class="publication-journal"><em>{e(record["journal"])}</em>. {e(locator)}.{e(online_note)}</p>',
    ]
    links = f'<a href="{e(link)}">DOI &rarr;</a>' if doi else f'<a href="{e(link)}">Journal issue &rarr;</a>'
    if record['pmid']:
        links += f'<a href="https://pubmed.ncbi.nlm.nih.gov/{e(record["pmid"])}/">PubMed &rarr;</a>'
    if record.get('source_url') and not record.get('pmid') and doi:
        links += f'<a href="{e(record["source_url"])}">Journal &rarr;</a>'
    if record.get('correction_url'):
        links += f'<a href="{e(record["correction_url"])}">Correction &rarr;</a>'
    lines += [f'                        <div class="publication-links">{links}</div>', '                    </article>']
    return '\n'.join(lines)


def render_list(records):
    groups = defaultdict(list)
    def archive_date(record):
        return record.get('online_date') or record['date']

    for record in sorted(records, key=lambda r: tuple(archive_date(r)), reverse=True):
        groups[archive_date(record)[0]].append(record)
    sections = []
    for year, group in groups.items():
        sections.append('\n'.join([
            f'            <section class="publication-year" aria-labelledby="year-{year}">',
            f'                <h2 id="year-{year}" class="year-heading">{year}</h2>',
            '                <div>', *(article(r) for r in group), '                </div>', '            </section>',
        ]))
    return '\n'.join(sections)


def render_page(template, records):
    if template.count(START) != 1 or template.count(NOTE) != 1:
        raise ValueError('The publication-list template changed. Review its markers before regenerating.')
    begin = template.index(START) + len(START)
    end = template.index(NOTE)
    if end <= begin:
        raise ValueError('Unexpected publication-list template order')
    return template[:begin] + '\n' + render_list(records) + '\n            ' + template[end:]


def main():
    entries = load_entries(ROOT / 'data' / 'publications.json')
    template = (ROOT / 'publications.html').read_text(encoding='utf-8')
    records = []
    for entry in entries:
        if entry.get('verified_metadata'):
            record = reviewed_record(entry)
            print(f'Using reviewed record: {record["title"]}', flush=True)
            records.append(record)
        else:
            print(f'Fetching {entry["doi"]}', flush=True)
            records.append(normalize(entry, fetch_crossref(entry['doi'])))
            time.sleep(0.3)
    page = render_page(template, records)
    out = ROOT / 'preview'
    out.mkdir(exist_ok=True)
    (out / 'publications.html').write_text(page, encoding='utf-8')
    shutil.copyfile(ROOT / 'style.css', out / 'style.css')
    (out / 'metadata.json').write_text(json.dumps(records, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'Generated {len(records)} entries. Review author names, publication dates, group authors and all links before publishing.')


if __name__ == '__main__':
    main()
