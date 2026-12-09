"""Disagreements between the sites, and corrections the merge respects."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import GOODREADS
from test_merge import DescribingOpenLibrary, library  # noqa: F401 -- library is a fixture
from test_sync import SyncingHardcover

from ook.core import db, merge
from ook.core.errors import NoResultError
from ook.core.ingest import ingest_file
from ook.core.plugins.books import book
from ook.core.plugins.corrections import (
    InvalidCorrectionError,
    correct,
    corrections,
    disagreements,
)
from ook.core.sync import sync_all

D = date.fromisoformat


# ------------------------------------------------------------------ disagreements

@pytest.fixture
def mort_on_two_editions(library):
    """Hardcover has Mort shelved as a hardback the other sites do not name."""
    library.execute("UPDATE staging_hardcover SET hardcover_edition_id = 2222 WHERE hardcover_book_id = 501")
    library.execute(
        "INSERT INTO hardcover_editions (hardcover_edition_id, found, hardcover_book_id, edition_format, publisher) "
        "VALUES (2222, true, 501, 'Hardcover', 'Gollancz')"
    )
    merge.merge_all()
    return library



def test_status_disagreements_say_which_rule_decided(library):
    items = {i.title: i for i in disagreements(kind="status").items}
    earnest = items["The Importance of Being Earnest"]
    assert earnest.sites == "goodreads: read; storygraph: dnf; hardcover: dnf"
    assert earnest.merged == "dnf (a dnf on StoryGraph or Hardcover beats a Goodreads read)"
    batman = items["Batman #77"]
    assert batman.sites == "goodreads: read; hardcover: want"
    assert batman.merged == "read (the furthest along of the sites)"


def test_goodreads_rounding_is_not_a_rating_disagreement(library):
    """Mort: Goodreads 5, StoryGraph 4.75, Hardcover 4.5 -- all rounding."""
    assert disagreements(kind="rating").items == []


def test_ratings_a_star_apart_disagree(library):
    library.execute("UPDATE staging_goodreads SET my_rating = 3 WHERE goodreads_book_id = 1001")
    [item] = disagreements(kind="rating").items
    assert (item.title, item.sites) == ("Mort", "goodreads: 3; storygraph: 4.75; hardcover: 4.5")
    assert item.merged == "4.75 from storygraph"


def test_storygraph_and_hardcover_half_a_star_apart_disagree(library):
    # 4.75 against 4.25; Goodreads' 5 is within a star of both.
    library.execute("UPDATE staging_hardcover SET my_rating = 4.25 WHERE hardcover_book_id = 501")
    assert [i.title for i in disagreements(kind="rating").items] == ["Mort"]
    assert disagreements(kind="rating", rating_tolerance=1.0).items == []


def test_edition_disagreements_show_each_sites_edition_and_the_choice(mort_on_two_editions):
    [item] = [i for i in disagreements(kind="edition").items if i.title == "Mort"]
    assert item.sites.startswith("goodreads: Paperback, Corgi, 1987; storygraph: Paperback, Corgi, 1987")
    assert item.merged == "Paperback, Corgi, 1987 (two or more sites agree)"
    assert item.corrected is False


def test_finish_dates_a_day_apart_are_not_news_but_further_apart_are(library):
    assert disagreements(kind="date").items == []  # Mort: Goodreads a day early
    library.execute("UPDATE staging_goodreads SET date_finished = DATE '2024-03-05' WHERE goodreads_book_id = 1001")
    [item] = disagreements(kind="date").items
    assert item.merged == "5 days apart: counted as one read"
    library.execute("UPDATE staging_goodreads SET date_finished = DATE '2024-01-05' WHERE goodreads_book_id = 1001")
    assert "separate reads" in disagreements(kind="date").items[0].merged


def test_missing_is_only_listed_when_asked_for(library):
    assert {i.kind for i in disagreements().items} <= {"status", "rating", "edition", "date"}
    missing = {i.title: i.merged for i in disagreements(kind="missing").items}
    assert missing["The Colour of Magic"] == "not on storygraph, hardcover"
    assert missing["Stormbreaker"] == "not on goodreads, storygraph"
    assert "Mort" not in missing


def test_an_unknown_kind_is_refused(library):
    with pytest.raises(InvalidCorrectionError, match="status, rating"):
        disagreements(kind="colour")


# ------------------------------------------------------------------ editions

def test_an_edition_can_be_corrected_to_the_one_a_site_has(mort_on_two_editions):
    """Hogfather: the sites agree on an edition, and it is the wrong one."""
    assert book("Mort").reads[0].hardcover_edition_id == 9001
    result = correct("Mort", edition="hardcover", note="I read the hardback")
    assert result.editions_read == ["2024-03-10: Hardcover, Gollancz"]
    [read] = book("Mort").reads
    assert (read.hardcover_edition_id, read.edition_named_by) == (2222, ["correction"])
    assert result.corrections[0].note == "I read the hardback"
    edition = db.query("SELECT times_read, sources FROM editions WHERE hardcover_edition_id = 2222")
    # Hardcover lists it too: that row marks the copy as owned.
    assert edition == [{"times_read": 1, "sources": ["hardcover", "correction"]}]


def test_a_corrected_disagreement_is_marked_so(mort_on_two_editions):
    correct("Mort", edition="hardcover")
    [item] = [i for i in disagreements(kind="edition").items if i.title == "Mort"]
    assert item.corrected is True
    assert item.merged == "Hardcover, Gollancz (your correction)"


def test_an_edition_can_be_corrected_by_isbn_for_one_read(library):
    library.execute("INSERT INTO isbn_lookups VALUES ('9780000000002', 800, 8888, now())")
    correct("Hogfather", edition="978-0-00-000000-2", read_finished=D("2023-12-23"))
    reads = book("Hogfather").reads
    assert [(r.finished, r.hardcover_edition_id) for r in reads] == [
        (D("2019-12-24"), None),
        (D("2023-12-23"), 8888),
    ]


def test_an_edition_can_be_given_by_its_hardcover_id(mort_on_two_editions):
    correct("Mort", edition="2222")
    assert book("Mort").reads[0].hardcover_edition_id == 2222


def test_an_edition_of_another_book_is_refused(library):
    with pytest.raises(InvalidCorrectionError, match="different book"):
        correct("Hogfather", edition="9780552131063")  # Mort's


def test_an_edition_ook_cannot_find_is_refused(library):
    """With no Hardcover token, ook can only use editions it already knows."""
    with pytest.raises(NoResultError, match="ISBN, a Hardcover edition id"):
        correct("Mort", edition="9789999999999")


def test_a_site_with_no_edition_of_the_book_is_refused(library):
    with pytest.raises(NoResultError, match="storygraph"):
        correct("Stormbreaker", edition="storygraph")


# ------------------------------------------------------------------ status and rating

def test_a_status_correction_reaches_the_last_read(library):
    correct("The Importance of Being Earnest", status="read", note="I did finish it")
    card = book("Earnest")
    assert card.status == "read"
    assert [r.status for r in card.reads] == ["read"]


def test_a_rating_can_be_corrected_or_removed(library):
    correct("Mort", rating=3.5)
    card = book("Mort")
    assert (card.my_rating, card.my_rating_source) == (3.5, "correction")
    correct("Mort", unrated=True)
    assert book("Mort").my_rating is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"status": "finished"}, "status must be one of"),
        ({"rating": 6.0}, "0.5 to 5"),
        ({"rating": 4.0, "unrated": True}, "not both"),
        ({}, "Nothing to correct"),
        ({"read_finished": D("2024-03-10")}, "goes with edition"),
        ({"clear": "everything"}, "clear takes"),
    ],
)
def test_bad_corrections_are_refused(library, arguments, message):
    with pytest.raises(InvalidCorrectionError, match=message):
        correct("Mort", **arguments)


# ------------------------------------------------------------------ keeping and clearing

def test_corrections_survive_reimports_and_syncs(library):
    correct("Mort", rating=2.0)
    ingest_file(GOODREADS)
    merge.merge_all()
    assert book("Mort").my_rating == 2.0
    sync_all(SyncingHardcover(), DescribingOpenLibrary())
    assert book("Mort").my_rating == 2.0


def test_clearing_one_field_keeps_the_others(library):
    correct("Mort", rating=2.0)
    correct("Mort", status="dnf")
    correct("Mort", clear="rating")
    card = book("Mort")
    assert (card.my_rating, card.status) == (4.75, "dnf")
    correct("Mort", clear="all")
    assert book("Mort").status == "read"


def test_every_correction_is_listed(library):
    correct("Mort", rating=2.0, note="harsher on a re-read")
    correct("Hogfather", status="dnf")
    listed = [(c.title, c.field, c.value, c.note) for c in corrections().corrections]
    assert listed == [
        ("Hogfather", "status", "dnf", None),
        ("Mort", "rating", "2", "harsher on a re-read"),
    ]


def test_a_correction_replaces_the_last_of_its_kind(library):
    correct("Mort", rating=2.0)
    correct("Mort", rating=3.0)
    assert [c.value for c in corrections().corrections] == ["3"]
