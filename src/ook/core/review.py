"""The year in review: one self-contained HTML page for a year of reading.

The page is facts, not prose: the numbers come from :mod:`ook.core.stats`,
the taste marks from :mod:`ook.core.taste` and the series from
:mod:`ook.core.series`, so the page always agrees with the commands. Charts
are inline SVG drawn here, with no script and nothing fetched but the
covers, which are linked from Hardcover rather than downloaded: building
the page needs no network, and a cover that cannot load -- offline, or
never there -- leaves a tile in the book's cover colour with its title.

Everything from the library is escaped on the way in, and a cover URL or
colour that does not look like one is dropped rather than trusted.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from html import escape
from typing import Any

from ook.core import db
from ook.core import series as series_core
from ook.core import stats as stats_core
from ook.core import taste as taste_core
from ook.core.errors import NoResultError

#: Most authors, genres and moods listed.
TOP = 8

_SAFE_URL = re.compile(r"^https?://[^\s\"'()<>\\]+$")
_SAFE_COLOUR = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass
class Review:
    """Everything the page shows for one year."""

    year: int
    previous: int | None
    total: stats_core.PeriodStats
    previous_total: stats_core.PeriodStats | None
    months: dict[int, stats_core.PeriodStats]
    ratings: list[stats_core.RatingCount]
    all_ratings: list[stats_core.RatingCount]
    reads: list[dict[str, Any]]
    authors: list[tuple[str, int]]
    new_authors: list[str]
    genres: list[tuple[str, int, float | None]]
    moods: list[tuple[str, int, float | None]]
    series: list[dict[str, Any]] = field(default_factory=list)
    made: date = field(default_factory=date.today)


def years_with_reads() -> list[int]:
    """Years with a read finished or given up on."""
    return [row["y"] for row in db.query(
        "SELECT DISTINCT year(finished) AS y FROM reads "
        "WHERE finished IS NOT NULL AND status IN ('read', 'dnf') ORDER BY 1"
    )]


def gather(year: int) -> Review:
    """Collect one year's reading.

    Raises:
        NoResultError: If no read finished or was given up on that year.
    """
    years = years_with_reads()
    if year not in years:
        known = ", ".join(map(str, years)) or "none yet"
        raise NoResultError(f"No read finished in {year}. Years with reads: {known}.")
    previous = max((y for y in years if y < year), default=None)

    by_month = stats_core.compute("month", year)
    reads = db.query(
        """
        SELECT r.book_id, r.status, r.started, r.finished, b.title, b.authors,
               b.cover_url, b.cover_color, b.hardcover_url, b.my_rating,
               b.community_rating, coalesce(e.pages, b.pages) AS pages,
               b.genres, b.moods
        FROM reads r
        JOIN books b USING (book_id)
        LEFT JOIN editions e USING (hardcover_edition_id)
        WHERE r.status IN ('read', 'dnf') AND year(r.finished) = ?
        ORDER BY r.finished, b.title
        """,
        [year],
    )
    finished = [r for r in reads if r["status"] == "read"]
    books = list({r["book_id"]: r for r in finished}.values())

    rated = taste_core.rated_books()
    return Review(
        year=year,
        previous=previous,
        total=by_month.total,
        previous_total=stats_core.compute("year", previous).total if previous else None,
        months={int(p.period[5:]): p for p in by_month.periods},
        ratings=by_month.ratings,
        all_ratings=stats_core.compute().ratings,
        reads=reads,
        authors=Counter(a for r in finished for a in r["authors"]).most_common(TOP),
        new_authors=_new_authors(year),
        genres=_tags(books, "genre", taste_core.scores("genre", rated)),
        moods=_tags(books, "mood", taste_core.scores("mood", rated)),
        series=_series(year, {r["book_id"] for r in finished}),
    )


def _new_authors(year: int) -> list[str]:
    """Authors whose first read, of any book, finished this year."""
    rows = db.query(
        """
        SELECT a AS author, min(r.finished) AS first, bool_or(r.finished IS NULL) AS undated
        FROM reads r JOIN books b USING (book_id), unnest(b.authors) AS t(a)
        WHERE r.status IN ('read', 'dnf')
        GROUP BY a
        """
    )
    return sorted(
        r["author"] for r in rows
        if not r["undated"] and r["first"] is not None and r["first"].year == year
    )


def _tags(
    books: list[dict[str, Any]], kind: str, scored: taste_core.Scores
) -> list[tuple[str, int, float | None]]:
    """The commonest genres or moods of the year's books, each with how far
    above or below your usual you rate it, where that rests on two books."""
    key = taste_core.KEYS[kind]
    counts: Counter[str] = Counter()
    spellings: dict[str, Counter[str]] = {}
    for book in books:
        keys = set()
        for name in book[f"{kind}s"]:
            k = key(name)
            if k:
                spellings.setdefault(k, Counter())[name.strip()] += 1
                keys.add(k)
        counts.update(keys)
    found = []
    for k, n in counts.most_common(TOP):
        score = scored.by_key.get(k)
        difference = score.difference if score and score.books >= taste_core.FIT_MIN_BOOKS else None
        found.append((spellings[k].most_common(1)[0][0], n, difference))
    return found


def _series(year: int, read_this_year: set[int]) -> list[dict[str, Any]]:
    """Series with a book read this year, and where the reader stands now."""
    states, _ = series_core.read_all()
    found = []
    for state in states.values():
        books = [b for b in state.books if b.book_id in read_this_year]
        if books:
            found.append({"progress": state.progress, "books": books})
    found.sort(key=lambda s: (-len(s["books"]), s["progress"].name))
    return found


# ------------------------------------------------------------------ the page

def render(review: Review) -> str:
    """The page, as one HTML document."""
    sections = [
        _numbers(review),
        _months(review),
        _covers(review),
        _highlights(review),
        _ratings(review),
        _people(review),
        _tags_section(review),
        _series_section(review),
    ]
    year = review.year
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{year} in books</title>
<style>{_CSS}</style>
</head>
<body>
<header>
  <p class="kicker">ook &middot; the year in review</p>
  <h1>{year} in books</h1>
  <p class="lede">{_lede(review)}</p>
</header>
{"".join(s for s in sections if s)}
<footer>Made by ook on {review.made.isoformat()} from your Goodreads, StoryGraph and Hardcover
reading. Covers and links from <a href="https://hardcover.app">Hardcover</a>.</footer>
</body>
</html>
"""


def _lede(review: Review) -> str:
    t = review.total
    parts = [f"{t.reads} book{'s' if t.reads != 1 else ''}"]
    if t.pages:
        parts.append(f"{t.pages:,} pages")
    if t.average_rating is not None:
        parts.append(f"rated {t.average_rating:.2f} on average")
    return " &middot; ".join(parts)


def _change(now: float | None, before: float | None, previous: int | None, digits: int = 0) -> str:
    if now is None or before is None or previous is None:
        return ""
    delta = round(now - before, digits)
    if delta == 0:
        return f'<span class="change">same as {previous}</span>'
    arrow, cls = ("&uarr;", "up") if delta > 0 else ("&darr;", "down")
    shown = f"{abs(delta):,.{digits}f}"
    return f'<span class="change {cls}">{arrow} {shown} on {previous}</span>'


def _numbers(review: Review) -> str:
    t, p, prev = review.total, review.previous_total, review.previous
    cards = [
        ("Books", f"{t.reads}", _change(t.reads, p and p.reads, prev)),
        ("Pages", f"{t.pages:,}", _change(t.pages, p and p.pages, prev)),
        ("Average rating", f"{t.average_rating:.2f}" if t.average_rating is not None else "&ndash;",
         _change(t.average_rating, p and p.average_rating, prev, 2)),
        ("Average length", f"{t.average_pages:,}" if t.average_pages else "&ndash;",
         _change(t.average_pages, p and p.average_pages, prev)),
        ("Given up", f"{t.dnfs}", ""),
        ("Re-reads", f"{t.rereads}", ""),
    ]
    if t.paced:
        cards.append(("Days a book", f"{t.median_days:g}", f'<span class="change">median, {t.paced} with dates</span>'))
    html = "".join(
        f'<div class="card"><div class="label">{label}</div><div class="value">{value}</div>{note}</div>'
        for label, value, note in cards
    )
    note = ""
    if t.pages_known < t.reads:
        note = f'<p class="note">Pages are known for {t.pages_known} of the {t.reads} books.</p>'
    return f'<section><h2>The year in numbers</h2><div class="cards">{html}</div>{note}</section>'


def _months(review: Review) -> str:
    counts = [review.months[m].reads if m in review.months else 0 for m in range(1, 13)]
    dnfs = [review.months[m].dnfs if m in review.months else 0 for m in range(1, 13)]
    pages = [review.months[m].pages if m in review.months else 0 for m in range(1, 13)]
    top = max(max(c + d for c, d in zip(counts, dnfs, strict=False)), 1)
    width, height, base = 720, 200, 160
    step = width / 12
    bars = []
    for i, (books, gave_up, p) in enumerate(zip(counts, dnfs, pages, strict=False)):
        x = i * step + step * 0.2
        w = step * 0.6
        h = books / top * (base - 30)
        hd = gave_up / top * (base - 30)
        tip = f"{_MONTHS[i]}: {books} book{'s' if books != 1 else ''}, {p:,} pages"
        if gave_up:
            tip += f", {gave_up} given up"
        bars.append(
            f'<g><title>{tip}</title>'
            f'<rect class="bar" x="{x:.1f}" y="{base - h:.1f}" width="{w:.1f}" height="{h:.1f}" rx="3"/>'
            + (f'<rect class="bar dnf" x="{x:.1f}" y="{base - h - hd:.1f}" width="{w:.1f}" height="{hd:.1f}" rx="3"/>' if gave_up else "")
            + (f'<text class="count" x="{x + w / 2:.1f}" y="{base - h - hd - 6:.1f}">{books}</text>' if books else "")
            + f'<text class="month" x="{x + w / 2:.1f}" y="{base + 18}">{_MONTHS[i]}</text>'
            + (f'<text class="pages" x="{x + w / 2:.1f}" y="{base + 34}">{p:,}p</text>' if p else "")
            + "</g>"
        )
    legend = '<p class="note">Books finished each month, with pages below.'
    legend += " Books given up on are stacked in a lighter colour.</p>" if any(dnfs) else "</p>"
    return (
        f'<section><h2>Month by month</h2><svg class="months" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="Books finished each month">{"".join(bars)}</svg>{legend}</section>'
    )


def _cover(read: dict[str, Any]) -> str:
    title = escape(read["title"])
    colour = read["cover_color"] if read["cover_color"] and _SAFE_COLOUR.match(read["cover_color"]) else "#2f5a45"
    image = ""
    if read["cover_url"] and _SAFE_URL.match(read["cover_url"]):
        image = f'<div class="image" style="background-image: url(\'{escape(read["cover_url"])}\')"></div>'
    tile = f'<div class="tile" style="background: {colour}"><span>{title}</span>{image}</div>'
    if read["hardcover_url"] and _SAFE_URL.match(read["hardcover_url"]):
        tile = f'<a href="{escape(read["hardcover_url"])}" title="{title}">{tile}</a>'
    rating = f"&#9733; {read['my_rating']:g}" if read["my_rating"] is not None else "unrated"
    if read["status"] == "dnf":
        rating = '<span class="dnf-mark">given up</span>'
    finished = read["finished"]
    when = f"{finished.day} {_MONTHS[finished.month - 1]}" if finished else ""
    return f'<figure class="book">{tile}<figcaption>{rating}<span>{escape(when)}</span></figcaption></figure>'


def _covers(review: Review) -> str:
    return (
        '<section><h2>Every book</h2><p class="note">In the order you finished them.</p>'
        f'<div class="wall">{"".join(_cover(r) for r in review.reads)}</div></section>'
    )


def _book(read: dict[str, Any], detail: str) -> str:
    author = escape(read["authors"][0]) if read["authors"] else ""
    by = f' <span class="by">by {author}</span>' if author else ""
    return f'<li><strong>{escape(read["title"])}</strong>{by} <span class="detail">{detail}</span></li>'


def _highlights(review: Review) -> str:
    finished = list({r["book_id"]: r for r in review.reads if r["status"] == "read"}.values())
    blocks = []

    rated = [r for r in finished if r["my_rating"] is not None]
    if rated:
        best = max(r["my_rating"] for r in rated)
        worst = min(r["my_rating"] for r in rated)
        blocks.append(("Rated highest", [_book(r, f"&#9733; {best:g}") for r in rated if r["my_rating"] == best][:4]))
        if worst < best:
            blocks.append(("Rated lowest", [_book(r, f"&#9733; {worst:g}") for r in rated if r["my_rating"] == worst][:4]))

    with_pages = [r for r in finished if r["pages"]]
    if len(with_pages) > 1:
        longest = max(with_pages, key=lambda r: r["pages"])
        shortest = min(with_pages, key=lambda r: r["pages"])
        blocks.append(("Longest and shortest", [
            _book(longest, f"{longest['pages']:,} pages"), _book(shortest, f"{shortest['pages']:,} pages"),
        ]))

    paced = [r for r in review.reads if r["status"] == "read" and r["started"] and r["finished"] >= r["started"]]
    if paced:
        fastest = min(paced, key=lambda r: (r["finished"] - r["started"]).days)
        days = (fastest["finished"] - fastest["started"]).days + 1
        blocks.append(("Read fastest", [_book(fastest, f"in {days} day{'s' if days != 1 else ''}")]))

    apart = sorted(
        (r for r in rated if r["community_rating"] is not None),
        key=lambda r: -abs(r["my_rating"] - r["community_rating"]),
    )[:3]
    if apart and abs(apart[0]["my_rating"] - apart[0]["community_rating"]) >= 0.25:
        blocks.append(("Where you and Hardcover's readers differ most", [
            _book(r, f"you &#9733; {r['my_rating']:g}, readers {r['community_rating']:.2f}") for r in apart
            if abs(r["my_rating"] - r["community_rating"]) >= 0.25
        ]))

    if not blocks:
        return ""
    html = "".join(f'<div class="block"><h3>{t}</h3><ul>{"".join(items)}</ul></div>' for t, items in blocks)
    return f'<section><h2>Highlights</h2><div class="blocks">{html}</div></section>'


def _ratings(review: Review) -> str:
    year = {r.rating: r.books for r in review.ratings}
    ever = {r.rating: r.books for r in review.all_ratings}
    if not year:
        return ""
    year_total, ever_total = sum(year.values()), sum(ever.values()) or 1
    ratings = sorted(set(year) | set(ever), reverse=True)
    # Shares, scaled so the largest of either fills the track.
    widest = max(max(year.get(r, 0) / year_total, ever.get(r, 0) / ever_total) for r in ratings)
    rows = []
    for rating in ratings:
        y_share = year.get(rating, 0) / year_total
        e_share = ever.get(rating, 0) / ever_total
        rows.append(
            f'<div class="rating-row"><span class="stars">&#9733; {rating:g}</span>'
            f'<span class="track"><span class="fill" style="width: {y_share / widest * 100:.1f}%"></span>'
            f'<span class="mark" style="left: {e_share / widest * 100:.1f}%" '
            f'title="All time: {e_share:.0%} of your books"></span></span>'
            f'<span class="share">{year.get(rating, 0)}</span></div>'
        )
    return (
        '<section><h2>Ratings</h2><p class="note">This year&rsquo;s books at each rating; '
        'the line marks your share of all time.</p>'
        f'<div class="ratings">{"".join(rows)}</div></section>'
    )


def _people(review: Review) -> str:
    if not review.authors:
        return ""
    items = "".join(
        f'<li><strong>{escape(name)}</strong> <span class="detail">{n} book{"s" if n != 1 else ""}</span></li>'
        for name, n in review.authors
    )
    new = ""
    if review.new_authors:
        new = f'<p><span class="label">New to you</span> {escape(", ".join(review.new_authors))}</p>'
    return f'<section><h2>Authors</h2><ul class="columns">{items}</ul>{new}</section>'


def _chips(tags: list[tuple[str, int, float | None]]) -> str:
    chips = []
    for name, n, difference in tags:
        mark = ""
        if difference is not None and abs(difference) >= 0.05:
            cls = "up" if difference > 0 else "down"
            mark = f' <span class="change {cls}">{difference:+.2f}</span>'
        chips.append(f'<span class="chip">{escape(name)} <span class="n">{n}</span>{mark}</span>')
    return "".join(chips)


def _tags_section(review: Review) -> str:
    if not (review.genres or review.moods):
        return ""
    return (
        '<section><h2>Genres and moods</h2><p class="note">How many of this year&rsquo;s books carry each '
        'of Hardcover readers&rsquo; tags; beside it, how far above or below your usual you rate it, '
        'across everything you have read.</p>'
        f'<h3>Genres</h3><div class="chips">{_chips(review.genres)}</div>'
        f'<h3>Moods</h3><div class="chips">{_chips(review.moods)}</div></section>'
    )


def _series_section(review: Review) -> str:
    if not review.series:
        return ""
    rows = []
    for entry in review.series:
        progress = entry["progress"]
        read = ", ".join(f"#{b.position:g} {b.title}" for b in entry["books"])
        if progress.next:
            now = f"next: #{progress.next.position:g} {progress.next.title}"
        elif progress.upcoming:
            now = f"caught up; #{progress.upcoming.position:g} is still to come"
        else:
            now = "caught up"
        rows.append(
            f'<tr><td><strong>{escape(progress.name)}</strong></td><td>{escape(read)}</td>'
            f'<td>{progress.read} of {progress.released}</td><td>{escape(now)}</td></tr>'
        )
    return (
        '<section><h2>Series</h2><table><thead><tr><th>Series</th><th>Read this year</th>'
        '<th>Read so far</th><th>Where you are</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></section>'
    )


_CSS = """
:root {
  --bg: #f6f3ec; --ink: #2b2a26; --muted: #6d6a62; --card: #fffdf8; --line: #e2dccd;
  --green: #2f5a45; --terracotta: #c8643f; --mustard: #d9a93a; --sage: #8fb08a;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #1b1f1d; --ink: #ece7dc; --muted: #a39f94; --card: #242a27; --line: #39403c;
    --green: #8fc5a5; --terracotta: #ec9873; --mustard: #e9c46a; --sage: #a9c9a4;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0 auto; max-width: 980px; padding: 48px 24px 64px;
  background: var(--bg); color: var(--ink);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
}
h1, h2, h3 { font-family: Georgia, "Book Antiqua", "Palatino Linotype", serif; font-weight: 700; }
h1 { font-size: 64px; line-height: 1; margin: 4px 0 12px; color: var(--green); }
h2 { font-size: 28px; margin: 0 0 12px; }
h3 { font-size: 18px; margin: 20px 0 8px; }
a { color: inherit; }
.kicker, .label { text-transform: uppercase; letter-spacing: .08em; font-size: 12px; color: var(--muted); }
.lede { font-size: 20px; color: var(--muted); margin: 0; }
section { margin-top: 48px; }
.note { color: var(--muted); font-size: 14px; margin: 4px 0 12px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 12px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.card .value { font-family: Georgia, serif; font-size: 34px; line-height: 1.2; }
.change { display: block; font-size: 13px; color: var(--muted); }
.chip .change { display: inline; }
.change.up { color: var(--green); }
.change.down { color: var(--terracotta); }
svg.months { width: 100%; height: auto; }
svg .bar { fill: var(--green); }
svg .bar.dnf { fill: var(--sage); }
svg text { fill: var(--muted); font-size: 12px; text-anchor: middle; }
svg text.count { fill: var(--ink); font-weight: 600; }
svg text.pages { font-size: 10px; }
.wall { display: grid; grid-template-columns: repeat(auto-fill, minmax(112px, 1fr)); gap: 18px 14px; }
.book { margin: 0; }
.book a { text-decoration: none; }
.tile {
  position: relative; aspect-ratio: 2 / 3; border-radius: 6px; overflow: hidden;
  box-shadow: 0 2px 6px rgba(0, 0, 0, .18); display: flex; align-items: flex-end; padding: 8px;
}
.tile span { color: #fff; font: 600 13px/1.2 Georgia, serif; text-shadow: 0 1px 2px rgba(0, 0, 0, .5); }
.tile .image { position: absolute; inset: 0; background-size: cover; background-position: center; }
.book figcaption { display: flex; justify-content: space-between; font-size: 13px; margin-top: 6px; color: var(--muted); }
.dnf-mark { color: var(--terracotta); }
.blocks { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; align-items: start; }
.block { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 4px 18px 12px; }
.block h3 { font-size: 15px; color: var(--muted); }
ul { margin: 0; padding: 0; list-style: none; }
li { margin: 6px 0; }
.by, .detail { color: var(--muted); }
.detail { font-size: 14px; white-space: nowrap; }
.columns { columns: 2 240px; }
.ratings { max-width: 560px; }
.rating-row { display: grid; grid-template-columns: 64px 1fr 32px; gap: 10px; align-items: center; margin: 6px 0; }
.track { position: relative; height: 14px; background: var(--line); border-radius: 7px; }
.fill { position: absolute; inset: 0 auto 0 0; background: var(--mustard); border-radius: 7px; }
.mark { position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--ink); }
.share { color: var(--muted); font-size: 14px; text-align: right; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip { background: var(--card); border: 1px solid var(--line); border-radius: 999px; padding: 4px 12px; font-size: 14px; }
.chip .n { color: var(--muted); }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 600; }
footer { margin-top: 64px; color: var(--muted); font-size: 13px; }
@media print {
  body { background: #fff; color: #000; }
  section { break-inside: avoid; }
}
"""
