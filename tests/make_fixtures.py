"""Write the made-up export files in tests/fixtures.

The fixtures are checked in; this script is how they were made, kept so they
can be regenerated after a change rather than edited by hand, which is easy
to get wrong with CSV quoting. Run it from the repository root:

    uv run python tests/make_fixtures.py

Every row is invented, but each reproduces something a real export does --
the comment above it says what. Headers are copied exactly from real exports.
"""

from __future__ import annotations

import csv
from pathlib import Path

FIXTURES = Path(__file__).with_name("fixtures")

GOODREADS_HEADER = [
    "Book Id", "Title", "Author", "Author l-f", "Additional Authors", "ISBN", "ISBN13",
    "My Rating", "Publisher", "Binding", "Number of Pages", "Year Published",
    "Original Publication Year", "Date Read", "Date Added", "Bookshelves",
    "Bookshelves with positions", "Exclusive Shelf", "My Review", "Spoiler",
    "Private Notes", "Read Count", "Owned Copies",
]

GOODREADS_ROWS = [
    # Series folded into the title; ISBNs wrapped as ="..."; a multi-line review.
    ["1001", "Mort (Discworld, #4)", "Terry Pratchett", "Pratchett, Terry", "",
     '="0552131067"', '="9780552131063"', "5", "Corgi", "Paperback", "288", "1987", "1987",
     "2024/03/09", "2024/02/01", "discworld, favorites", "discworld (#4), favorites (#1)",
     "read", "Loved it.\nDeath is wonderful.", "", "", "1", "1"],
    # Unrated (0) and no ISBN, as for many Kindle editions.
    ["1002", "The Colour of Magic (Discworld, #1)", "Terry Pratchett", "Pratchett, Terry", "",
     '=""', '=""', "0", "Corgi", "Kindle Edition", "", "2012", "1983",
     "", "2024/02/02", "to-read, discworld", "to-read (#1), discworld (#1)",
     "to-read", "", "", "", "0", "0"],
    # A custom exclusive shelf; runs of spaces inside a name; additional
    # authors who are really artists; read twice, no finish date.
    ["1003", "Batman #77", "Tom     King", "King, Tom", "Tony S. Daniel, Mikel Janín",
     '=""', '=""', "3", "DC", "ebook", "24", "2019", "",
     "", "2023/05/05", "comics, batman", "comics (#3), batman (#2)",
     "comics", "", "", "", "2", "0"],
    # Currently reading, with a read count of 1 as Goodreads sometimes gives.
    ["1004", "Piranesi", "Susanna Clarke", "Clarke, Susanna", "",
     '="1635575630"', '="9781635575637"', "0", "Bloomsbury", "Hardcover", "272", "2020", "2020",
     "", "2026/11/01", "currently-reading", "currently-reading (#1)",
     "currently-reading", "", "", "", "1", "0"],
    # Marked read, though another site says it was abandoned; a spoiler review.
    ["1005", "The Importance of Being Earnest", "Oscar Wilde", "Wilde, Oscar", "",
     '="0486264785"', '="9780486264783"', "2", "Dover", "Paperback", "54", "1990", "1895",
     "2025/05/01", "2025/04/20", "", "",
     "read", "The ending is a twist.", "true", "Assigned at school.", "1", "0"],
]

STORYGRAPH_HEADER = [
    "Title", "Authors", "Contributors", "ISBN/UID", "Format", "Read Status", "Date Added",
    "Last Date Read", "Dates Read", "Read Count", "Moods", "Pace",
    "Character- or Plot-Driven?", "Strong Character Development?", "Loveable Characters?",
    "Diverse Characters?", "Flawed Characters?", "Star Rating", "Review", "Content Warnings",
    "Content Warning Description", "Tags", "Owned?",
]

STORYGRAPH_ROWS = [
    # A read with a start and a finish; quarter stars; moods and the questions.
    ["Mort", "Terry Pratchett", "", "9780552131063", "paperback", "read", "2024/02/01",
     "2024/03/10", "2024/03/02-2024/03/10", "1", "adventurous, funny", "fast", "A mix", "Yes",
     "Yes", "", "It's complicated", "4.75", "Loved it.", "", "", "discworld, favorites", "Yes"],
    # An extra edition of a book already listed: no status, no reading data.
    ["Mort", "Terry Pratchett", "", "9780062225719", "hardcover", "", "",
     "", "", "", "", "", "", "", "", "", "", "", "", "", "", "discworld", "No"],
    # Currently reading.
    ["Piranesi", "Susanna Clarke", "", "9781635575637", "hardcover", "currently-reading",
     "2026/11/01", "", "", "0", "", "", "", "", "", "", "", "", "", "", "", "", "No"],
    # Did not finish, with only the date it was abandoned.
    ["The Importance of Being Earnest", "Oscar Wilde", "", "9780486264783", "paperback",
     "did-not-finish", "2025/04/20", "2025/05/02", "2025/05/02", "1", "", "", "", "", "", "",
     "", "", "", "", "", "", "No"],
    # Read twice: two reads, comma separated, one without a start date.
    ["Hogfather", "Terry Pratchett", "", "9780552154284", "paperback", "read", "2019/12/01",
     "2023/12/23", "2019/12/24, 2023/12/18-2023/12/23", "2", "", "", "", "", "", "", "", "5.0",
     "", "", "", "discworld", "Yes"],
    # An audiobook with narrators credited; a ten-digit ISBN; to-read.
    ["Tomorrow, and Tomorrow, and Tomorrow", "Gabrielle Zevin",
     "Julian Cihi (Narrator), Jennifer Kim (Narrator)", "0593321200", "audio", "to-read",
     "2025/01/05", "", "", "0", "", "", "", "", "", "", "", "", "", "", "", "", "No"],
    # Two authors, and StoryGraph's own id where an ISBN would be.
    ["Good Omens", "Terry Pratchett, Neil Gaiman", "", "a1b2c3d4", "paperback", "to-read",
     "2025/01/06", "", "", "0", "", "", "", "", "", "", "", "", "", "", "", "", "No"],
]

HARDCOVER_HEADER = [
    "Title", "Author", "Series", "Status", "Privacy", "Hardcover Book ID", "Hardcover Edition ID",
    "ISBN 10", "ISBN 13", "ASIN", "Media", "Country Code", "Language Code", "Binding", "Pages",
    "Duration in Seconds", "Publish Date", "Publisher", "Genres", "Moods", "Tags",
    "Content Warnings", "Lists", "Date Added", "Date Started", "Date Finished", "Rating", "Review",
    "Review Contains Spoilers", "Sponsored Review", "Review Date", "Review URL",
    "Review Media URL", "Private Notes", "Owned", "Compilation", "Review Slate",
]

HARDCOVER_ROWS = [
    # Series with a position; JSON arrays; a review with its rich-text twin.
    ["Mort", "Terry Pratchett", "Discworld (#4.0)", "Read", "Public", "501", "9001",
     "0552131067", "9780552131063", "", "Book", "gb", "en", "", "288", "", "1987-01-01", "Corgi",
     '["fantasy"]', '["funny", "adventurous"]', '["Plot driven"]', "", "Discworld, Favorites",
     "2024-02-01", "2024-03-02", "2024-03-10", "4.5", "Loved it.", "false", "false",
     "2024-03-10T00:00:00Z", "", "", "", "true", "No",
     '{"document"=>{"object"=>"document", "children"=>[]}}'],
    # A comic with no author at all, marked to-read here though read elsewhere.
    ["Batman #77", "", "", "Want to Read", "Public", "502", "9002",
     "", "", "", "Book", "", "", "", "", "", "", "", "", "", "", "", "Comics, Batman",
     "2023-05-05", "", "", "", "", "false", "false", "", "", "", "", "false", "No", ""],
    # Narrators credited in the author column; an audiobook's length.
    ["Tomorrow, and Tomorrow, and Tomorrow",
     "Jennifer Kim (Narrator), Julian Cihi (Narrator), Gabrielle Zevin", "", "Want to Read",
     "Public", "503", "9003", "", "", "B09N5S3FFC", "Audio", "us", "en", "", "", "49920",
     "2022-07-05", "Random House Audio", "", "", "", "", "", "2025-01-05", "", "", "", "",
     "false", "false", "", "", "", "", "false", "No", ""],
    # A series name with brackets of its own, and a finish with no start.
    ["Stormbreaker", "Anthony Horowitz", "Alex Rider (Books) (#1.0)", "Read", "Public", "504",
     "9004", "0142406112", "9780142406113", "", "Book", "us", "en", "", "234", "", "2006-03-16",
     "Puffin", "", "", "", "", "", "2022-01-01", "", "2022-01-01", "4.0", "", "false", "false",
     "", "", "", "", "false", "No", ""],
    # A series with no position; did not finish; a foreword credited.
    ["The Importance of Being Earnest", "Oscar Wilde, Jane Doe (Foreword)", "Dover Thrift Editions",
     "Did Not Finish", "Public", "505", "9005", "0486264785", "9780486264783", "", "Book", "us",
     "en", "", "54", "", "1990-01-01", "Dover", "", "", "", "", "", "2025-04-20", "2025-04-28",
     "2025-05-02", "", "", "false", "false", "", "", "", "", "false", "No", ""],
]


# A second library, in tests/fixtures/international: books whose titles and
# authors are written differently on each site, or in scripts other than
# Latin. Each book is on both sites and should merge into one. Kept apart
# from the main fixtures so the many tests that count those are unaffected.

INTERNATIONAL_GOODREADS_ROWS = [
    # Accents on one site, none on the other; different capitalisation.
    ["2001", "Cien años de soledad", "Gabriel García Márquez", "García Márquez, Gabriel", "",
     '=""', '=""', "5", "Sudamericana", "Paperback", "471", "1967", "1967",
     "2024/06/30", "2024/06/01", "", "", "read", "", "", "", "1", "0"],
    # Cyrillic title and author.
    ["2002", "Мастер и Маргарита", "Михаил Булгаков", "Булгаков, Михаил", "",
     '=""', '=""', "4", "", "Paperback", "480", "1967", "1967",
     "2024/08/15", "2024/08/01", "", "", "read", "", "", "", "1", "0"],
    # Japanese, with no spaces between words or in the author's name.
    ["2003", "ノルウェイの森", "村上春樹", "村上春樹", "",
     '=""', '=""', "0", "講談社", "Paperback", "", "1987", "1987",
     "", "2025/01/10", "to-read", "to-read (#1)", "to-read", "", "", "", "0", "0"],
    # An author with one name.
    ["2004", "The Odyssey", "Homer", "Homer", "Emily Wilson",
     '=""', '=""', "0", "Norton", "Hardcover", "592", "2017", "-700",
     "", "2025/02/01", "to-read", "to-read (#2)", "to-read", "", "", "", "0", "0"],
    # A generational suffix that the other site leaves off.
    ["2005", "Slaughterhouse-Five", "Kurt Vonnegut Jr.", "Vonnegut Jr., Kurt", "",
     '=""', '=""', "4", "Dell", "Paperback", "275", "1991", "1969",
     "2023/11/11", "2023/11/01", "", "", "read", "", "", "", "1", "0"],
]

INTERNATIONAL_STORYGRAPH_ROWS = [
    ["Cien Años de Soledad", "Gabriel Garcia Marquez", "", "b1c2d3e4", "paperback", "read",
     "2024/06/01", "2024/06/30", "2024/06/10-2024/06/30", "1", "", "", "", "", "", "", "",
     "5.0", "", "", "", "", "No"],
    ["Мастер и Маргарита", "Михаил Булгаков", "", "c1d2e3f4", "paperback", "read",
     "2024/08/01", "2024/08/15", "2024/08/02-2024/08/15", "1", "", "", "", "", "", "", "",
     "4.0", "", "", "", "", "No"],
    ["ノルウェイの森", "村上春樹", "", "d1e2f3a4", "paperback", "to-read",
     "2025/01/10", "", "", "0", "", "", "", "", "", "", "", "", "", "", "", "", "No"],
    ["The Odyssey", "Homer", "Emily Wilson (Translator)", "e1f2a3b4", "hardcover", "to-read",
     "2025/02/01", "", "", "0", "", "", "", "", "", "", "", "", "", "", "", "", "No"],
    ["Slaughterhouse-Five", "Kurt Vonnegut", "", "f1a2b3c4", "paperback", "read",
     "2023/11/01", "2023/11/11", "2023/11/04-2023/11/11", "1", "", "", "", "", "", "", "",
     "4.0", "", "", "", "", "No"],
]


def write(name: str, header: list[str], rows: list[list[str]]) -> None:
    for row in rows:
        assert len(row) == len(header), (name, row[0], len(row), len(header))
    (FIXTURES / name).parent.mkdir(parents=True, exist_ok=True)
    with (FIXTURES / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    FIXTURES.mkdir(exist_ok=True)
    write("goodreads_library_export.csv", GOODREADS_HEADER, GOODREADS_ROWS)
    write("storygraph_export.csv", STORYGRAPH_HEADER, STORYGRAPH_ROWS)
    write("hardcover_export.csv", HARDCOVER_HEADER, HARDCOVER_ROWS)
    write("international/goodreads_library_export.csv", GOODREADS_HEADER, INTERNATIONAL_GOODREADS_ROWS)
    write("international/storygraph_export.csv", STORYGRAPH_HEADER, INTERNATIONAL_STORYGRAPH_ROWS)


if __name__ == "__main__":
    main()
