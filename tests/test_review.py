"""The year-in-review page.

Most tests use stats' small library: 2025 has Dune; 2026 has Mort (after
an undated read), Dune again, Unknown Length, and Earnest given up on.
"""

from __future__ import annotations

import pytest
from test_merge import library  # noqa: F401 -- library is a fixture
from test_stats import shelf  # noqa: F401 -- shelf is a fixture

from ook import config
from ook.core import db, review
from ook.core.errors import NoResultError
from ook.core.plugins.review import year_in_review
from ook.core.stats import compute

AUTHORS = {1: "Terry Pratchett", 2: "Frank Herbert", 3: "Oscar Wilde", 6: "New Person"}


@pytest.fixture
def books(shelf):
    for book_id, author in AUTHORS.items():
        shelf.execute("UPDATE books SET authors = [?] WHERE book_id = ?", [author, book_id])
    return shelf


def page(year: int) -> str:
    return review.render(review.gather(year))


# ------------------------------------------------------------------ what it gathers

def test_the_numbers_are_the_stats_commands(books):
    gathered = review.gather(2026)
    assert gathered.total == compute("month", 2026).total
    assert (gathered.previous, gathered.previous_total.reads) == (2025, 1)
    assert sorted(gathered.months) == [3, 4]


def test_new_authors_are_those_first_read_this_year(books):
    """Pratchett has an undated read, so may well be older; Herbert was read
    in 2025. A book given up on counts as reading its author."""
    assert review.gather(2026).new_authors == ["New Person", "Oscar Wilde"]
    assert review.gather(2025).new_authors == ["Frank Herbert"]


def test_a_year_without_reads_names_the_years_with_them(books):
    with pytest.raises(NoResultError, match="No read finished in 2019. Years with reads: 2025, 2026."):
        review.gather(2019)


def test_series_read_this_year(library):
    [year] = [r["y"] for r in db.query(
        "SELECT year(r.finished) AS y FROM reads r WHERE r.book_id = 501 AND r.finished IS NOT NULL"
    )]
    names = [s["progress"].name for s in review.gather(year).series]
    assert names == ["Discworld", "Discworld - Death"]


# ------------------------------------------------------------------ the page

def test_the_page_shows_the_year(books):
    html = page(2026)
    assert "<title>2026 in books</title>" in html
    assert "3 books" in html
    for title in ("Mort", "Dune", "Unknown Length", "Earnest"):
        assert title in html
    assert "given up" in html
    assert "on 2025" in html          # compared with the year before


def test_the_first_year_has_nothing_to_compare_with(books):
    html = page(2025)
    assert '<span class="change up">' not in html and '<span class="change down">' not in html
    assert "same as" not in html


def test_a_book_without_a_cover_is_a_tile_with_its_title(books):
    html = page(2026)
    assert '<div class="tile" style="background: #2f5a45"><span>Mort</span></div>' in html


def test_a_cover_is_linked_from_hardcover(books):
    books.execute(
        "UPDATE books SET cover_url = 'https://assets.hardcover.app/mort.jpg', cover_color = '#112233', "
        "hardcover_url = 'https://hardcover.app/books/mort' WHERE book_id = 1"
    )
    html = page(2026)
    assert "background-image: url('https://assets.hardcover.app/mort.jpg')" in html
    assert 'style="background: #112233"' in html
    assert '<a href="https://hardcover.app/books/mort"' in html


def test_unsafe_urls_and_colours_are_dropped(books):
    books.execute(
        "UPDATE books SET cover_url = 'javascript:alert(1)', cover_color = 'red; background: url(x)', "
        "hardcover_url = 'https://x.test/\" onmouseover=\"alert(1)' WHERE book_id = 1"
    )
    html = page(2026)
    assert "javascript:" not in html and "onmouseover" not in html
    assert "red; background" not in html


def test_titles_and_names_are_escaped(books):
    books.execute("""UPDATE books SET title = '<script>alert(1)</script> & "Co"' WHERE book_id = 1""")
    books.execute("""UPDATE books SET authors = ['<b>Pratchett</b>'] WHERE book_id = 1""")
    html = page(2026)
    assert "<script>" not in html and "<b>Pratchett" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;Co&quot;" in html


def test_highlights(books):
    html = page(2026)
    assert "Rated highest" in html and "Read fastest" in html
    assert "in 1 day" in html          # Dune's re-read, started and finished on one day


# ------------------------------------------------------------------ the plugin

def test_the_plugin_writes_the_latest_year_to_the_output_folder(books, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "output_dir", lambda: tmp_path / "output")
    written = year_in_review()
    assert written.path == str(tmp_path / "output" / "year-in-review-2026.html")
    assert (written.year, written.books, written.compared_with) == (2026, 3, 2025)
    assert "2026 in books" in (tmp_path / "output" / "year-in-review-2026.html").read_text(encoding="utf-8")


def test_the_plugin_writes_where_it_is_told(books, tmp_path):
    target = tmp_path / "pages" / "dune.html"
    assert year_in_review(year=2025, output=target).path == str(target)
    assert target.exists()


def test_an_empty_library_is_refused(empty_conn):
    with pytest.raises(NoResultError, match="No read has a finish date yet"):
        year_in_review()
