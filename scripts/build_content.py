"""Generate review-only HTML from the public lab content JSON files.

Run from any directory: python scripts/build_content.py
The source pages are never overwritten. Only content-preview/ is written.
"""
from calendar import month_name
from datetime import date
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from textwrap import indent
from urllib.parse import urlsplit
import json
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
PAGES = ('index.html', 'news.html', 'people.html', 'research.html', 'publications.html')


def read_json(name):
    result = json.loads((ROOT / 'data' / name).read_text(encoding='utf-8'))
    if not isinstance(result, dict):
        raise ValueError(f'{name} must contain a JSON object')
    return result


def string(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Missing or empty {key}: {obj}')
    return value.strip()


def items(obj, key):
    value = obj.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f'{key} must be a list')
    return value


def strings(obj, key):
    values = items(obj, key)
    if any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError(f'{key} must contain nonempty strings')
    return [v.strip() for v in values]


def slug(value):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', value):
        raise ValueError(f'Invalid id (use lowercase letters, numbers and hyphens): {value}')
    return value


def event_date(value):
    if not re.fullmatch(r'\d{4}-\d{2}(?:-\d{2})?', value):
        raise ValueError(f'Use YYYY-MM or YYYY-MM-DD: {value}')
    parts = [int(p) for p in value.split('-')]
    d = date(*parts) if len(parts) == 3 else date(*parts, 1)
    label = f'{month_name[d.month]} {d.year}'
    if len(parts) == 3:
        label = f'{d.day} {label}'
    return d, label


def safe_url(value):
    url = urlsplit(value)
    if url.scheme in ('http', 'https') and url.netloc and not url.username and not url.password:
        return escape(value, quote=True)
    if not url.scheme and not url.netloc and (url.path in PAGES or (not url.path and url.fragment)):
        return escape(value, quote=True)
    raise ValueError(f'Unsupported link: {value}')


def image_tag(obj, css_class=None):
    image = obj.get('image')
    if image is None:
        return ''
    path = string(image, 'path')
    parts = PurePosixPath(path).parts
    if len(parts) < 2 or parts[0] != 'images' or '..' in parts or not re.fullmatch(r'images/[A-Za-z0-9_./-]+', path):
        raise ValueError(f'Use a local path under images/: {path}')
    image_file = ROOT / path
    if not image_file.is_file() or not image_file.resolve().is_relative_to((ROOT / 'images').resolve()):
        raise ValueError(f'Image not found: {path}')
    if image_file.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif'):
        raise ValueError(f'Unsupported image file type: {path}')
    alt = escape(string(image, 'alt'), quote=True)
    cls = f' class="{css_class}"' if css_class else ''
    tag = f'<img{cls} src="{escape(path, quote=True)}" alt="{alt}" loading="lazy">'
    if css_class:
        return tag
    caption = image.get('caption', '')
    return '<figure>' + tag + (f'<figcaption class="image-caption">{escape(caption)}</figcaption>' if caption else '') + '</figure>'


def links(obj):
    return ' '.join(f'<a href="{safe_url(string(link, "url"))}">{escape(string(link, "label"))} &rarr;</a>' for link in items(obj, 'links'))


class RegionParser(HTMLParser):
    """Locate an exact element's source span while preserving all other source text."""
    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, source, tag, attr, value):
        super().__init__(convert_charrefs=False)
        self.source, self.tag, self.attr, self.value = source, tag, attr, value
        self.offsets = [0]
        for line in source.splitlines(keepends=True):
            self.offsets.append(self.offsets[-1] + len(line))
        self.stack, self.matches = [], []
        self.feed(source)
        self.close()

    def source_offset(self):
        row, col = self.getpos()
        return self.offsets[row - 1] + col

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            return
        attrs = dict(attrs)
        self.stack.append((tag, self.source_offset(), tag == self.tag and attrs.get(self.attr) == self.value))

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            raise ValueError(f'Unexpected closing tag </{tag}>; check the source HTML structure')
        _, start, matched = self.stack.pop()
        if matched:
            end = self.source.index('>', self.source_offset()) + 1
            self.matches.append((start, end))


def replace_element(source, tag, attr, value, content):
    parser = RegionParser(source, tag, attr, value)
    if len(parser.matches) != 1 or parser.stack:
        raise ValueError(f'Expected one complete {tag} with {attr}={value}; inspect source HTML before continuing')
    start, end = parser.matches[0]
    line_start = source.rfind('\n', 0, start) + 1
    indent = source[line_start:start]
    if indent.strip():
        indent = ''
    content = '\n'.join(line.rstrip() for line in content.strip().split('\n') if line.strip())
    content = content.replace('\n', '\n' + indent)
    return source[:start] + content + source[end:]


def prepare_events(data, key):
    events = items(data, key)
    used = set()
    for event in events:
        event_id = slug(string(event, 'id'))
        if event_id in used:
            raise ValueError(f'Duplicate {key} id: {event_id}')
        used.add(event_id)
        event_date(string(event, 'date'))
        string(event, 'title')
        string(event, 'summary')
        if key == 'news':
            string(event, 'category')
    return sorted(events, key=lambda r: event_date(r['date'])[0], reverse=True)


def block(value, spaces):
    """Indent a generated HTML fragment, leaving no whitespace on empty lines."""
    return indent(value, " " * spaces)


def render_event(event, journal=False):
    prefix = 'journal-' if journal else 'news-'
    day = string(event, 'date')
    _, label = event_date(day)
    category = 'Journal club' if journal else string(event, 'category')
    detail = ''
    if journal and event.get('citation'):
        detail = f'<p>{escape(string(event, "citation"))}</p>'
    event_links = links(event)
    photo = image_tag(event)
    extra = '\n'.join(v for v in (event_links, photo) if v)
    return f'''<article id="{prefix}{slug(event['id'])}" class="news-entry">
    <div class="news-date"><time datetime="{day}">{label}</time></div>
    <div class="news-content">
        <p class="news-category">{escape(category)}</p>
        <h3>{escape(event['title'])}</h3>
{block(detail, 8)}
        <p>{escape(event['summary'])}</p>
{block(extra, 8)}
    </div>
</article>'''


def render_home(news, limit):
    entries = []
    for event in news[:limit]:
        _, label = event_date(event['date'])
        entries.append(f'''<article class="home-news-item">
    <time datetime="{event['date']}">{label}</time>
    <h3><a href="news.html#news-{slug(event['id'])}">{escape(event['title'])}</a></h3>
</article>''')
    body = '\n'.join(entries) or '<p>Lab updates will be posted here.</p>'
    return f'''<div id="news">
    <h2 class="section-heading">Lab News</h2>
    <!-- Generated from data/news.json. Edit the data, not this list. -->
{block(body, 4)}
    <a class="text-link" href="news.html">View all lab news &rarr;</a>
    <br>
    <a class="text-link" href="news.html#journal-club">Journal club &rarr;</a>
</div>'''


def render_news(news):
    body = '\n'.join(render_event(event) for event in news) or '<p>Lab updates will be posted here.</p>'
    return f'''<div class="news-list">
    <!-- Generated from data/news.json. -->
{block(body, 4)}
</div>'''


def render_journal(entries, data):
    body = '\n'.join(render_event(event, journal=True) for event in entries)
    placeholder = '' if entries else '<p>Future reading lists and public discussion notes will be posted here when available.</p>'
    listing = '<div class="news-list">\n' + block(body, 4) + '\n</div>' if body else ''
    return f'''<section id="journal-club" class="news-section journal-section" aria-labelledby="journal-heading">
    <div class="split-layout">
        <div>
            <h2 id="journal-heading" class="section-heading">Journal club</h2>
            <p class="section-description">Reading and discussing original research in neuroscience.</p>
        </div>
        <div>
            <p>{escape(string(data, 'journal_intro'))}</p>
            {placeholder}
        </div>
    </div>
    <!-- Generated from data/news.json. -->
{block(listing, 4)}
</section>'''


def render_lead(lead):
    photo = image_tag(lead, 'member-photo')
    positions = []
    for entry in items(lead, 'positions'):
        affiliations = '<br>'.join(escape(a) for a in strings(entry, 'affiliations'))
        positions.append(f'<p class="profile-role">{escape(string(entry, "role"))}</p>\n<p class="profile-affiliation">{affiliations}</p>')
    bio = '\n'.join(f'<p>{escape(p)}</p>' for p in strings(lead, 'bio'))
    positions_html = '\n'.join(positions)
    return f'''<section class="people-profile" aria-labelledby="lead-name">
    <!-- Generated from data/people.json. -->
    <div class="profile-layout">
        <div>
{block(photo, 12)}
            <p class="eyebrow">Group lead</p>
            <h2 id="lead-name" class="profile-name">{escape(string(lead, 'name'))}</h2>
{block(positions_html, 12)}
            <div class="profile-links">{links(lead)}</div>
        </div>
        <div class="profile-bio">
{block(bio, 12)}
        </div>
    </div>
</section>'''


def render_training(lead):
    rows = []
    for row in items(lead, 'training'):
        rows.append(f'<div class="training-row"><dt>{escape(string(row, "period"))}</dt><dd><strong>{escape(string(row, "role"))}</strong><span>{escape(string(row, "institution"))}</span></dd></div>')
    return '<dl class="training-list">\n' + block('\n'.join(rows), 4) + '\n</dl>'


GROUPS = ('Graduate students', 'Research staff', 'Alumni', 'Collaborators')




def render_team(data):
    members = items(data, 'members')
    grouped = {group: [] for group in GROUPS}
    seen = set()

    for member in members:
        mid = slug(string(member, 'id'))

        if mid in seen:
            raise ValueError(f'Duplicate member id: {mid}')
        seen.add(mid)

        group = string(member, 'group')
        if group not in grouped:
            raise ValueError(f'Unknown group: {group}; use one of {GROUPS}')

        photo = image_tag(member, 'member-photo')

        interests = ' &middot; '.join(
            escape(x) for x in strings(member, 'interests')
        )

        interest_line = (
            '<div class="member-interests">'
            '<strong>Research interests</strong>'
            f'<p>{interests}</p>'
            '</div>'
        ) if interests else ''

        bio = '\n'.join(
            f'<p>{escape(p)}</p>'
            for p in strings(member, 'bio')
        )

        note = member.get('lab_note', '')
        note_html = (
            '<blockquote class="member-lab-note">'
            f'<p>{escape(note)}</p>'
            '</blockquote>'
        ) if note else ''

        grouped[group].append(f'''<article class="member-profile profile-layout" id="member-{mid}">
    <div class="member-image">
        {photo}
        <h4 class="member-name">{escape(string(member, 'name'))}</h4>
        <p class="profile-role">{escape(string(member, 'role'))}</p>
    </div>
    <div class="profile-bio">
        {bio}
        {interest_line}
        {note_html}
        <div class="profile-links">{links(member)}</div>
    </div>
</article>''')

    groups = '\n'.join(
        '<h3>' + escape(group) + '</h3>\n'
        + '\n'.join(grouped[group])
        for group in GROUPS if grouped[group]
    )

    placeholder = (
        '' if members
        else '<p>Member profiles will be added as they are prepared.</p>'
    )

    return f'''<section class="editorial-section" aria-labelledby="team-heading">
    <div class="split-layout">
        <h2 id="team-heading" class="section-heading">Our team</h2>
        <div>
            <p class="section-description">{escape(string(data, 'team_intro'))}</p>
            {placeholder}
            <a class="text-link" href="index.html#contact">Research collaboration &rarr;</a>
        </div>
    </div>
    <!-- Generated from data/people.json. -->
{block(groups, 4)}
</section>'''


def build():
    news_data = read_json('news.json')
    people_data = read_json('people.json')
    news = prepare_events(news_data, 'news')
    journal = prepare_events(news_data, 'journal_club')
    limit = news_data.get('home_limit', 3)
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError('home_limit must be an integer from 1 to 10')
    pages = {name: (ROOT / name).read_text(encoding='utf-8') for name in PAGES}
    lead = people_data['lead']
    pages['index.html'] = replace_element(pages['index.html'], 'div', 'id', 'news', render_home(news, limit))
    lab_news = ('<section id="lab-news" class="news-section" aria-labelledby="news-heading">\n'
                '    <h2 id="news-heading" class="section-heading">Lab news</h2>\n'
                + block(render_news(news), 4) + '\n</section>')
    pages['news.html'] = replace_element(pages['news.html'], 'section', 'id', 'lab-news', lab_news)
    pages['news.html'] = replace_element(pages['news.html'], 'section', 'id', 'journal-club', render_journal(journal, news_data))
    pages['people.html'] = replace_element(pages['people.html'], 'section', 'class', 'people-profile', render_lead(lead))
    pages['people.html'] = replace_element(pages['people.html'], 'dl', 'class', 'training-list', render_training(lead))
    pages['people.html'] = replace_element(pages['people.html'], 'section', 'aria-labelledby', 'team-heading', render_team(people_data))
    return pages, len(news), len(journal), len(items(people_data, 'members'))


def main():
    pages, count_news, count_journal, count_people = build()
    out = ROOT / 'content-preview'
    out.mkdir(exist_ok=True)
    for name, html in pages.items():
        (out / name).write_text(html, encoding='utf-8')
    shutil.copyfile(ROOT / 'style.css', out / 'style.css')
    images = ROOT / 'images'
    if images.is_dir():
        if images.is_symlink() or any(p.is_symlink() for p in images.rglob('*')):
            raise ValueError('Use ordinary files and directories, not symbolic links, in images/')
        shutil.copytree(images, out / 'images', dirs_exist_ok=True)
    print(f'Generated {count_news} news entries, {count_journal} journal club entries, {count_people} team members and one group lead.')
    print('Review content-preview/. Only index.html, news.html and people.html need publishing.')


if __name__ == '__main__':
    main()
