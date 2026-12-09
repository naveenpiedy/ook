-- ook -- DuckDB schema.
--
-- Design notes:
--   * Your reading arrives from three sites -- Goodreads, StoryGraph and
--     Hardcover -- each with its own export format and its own idea of what a
--     book is. Each lands first in a staging table of its own, one row per
--     row of the file, typed but otherwise as the site said it. Nothing is
--     merged at this stage: that happens later, into tables built for
--     answering questions, once the rules for disagreements are settled.
--   * Every staging table carries the same core columns under the same names
--     (title, authors, isbn13, status, my_rating, date_finished, ...), so
--     the `staged_books` view can put all three side by side.
--   * Multi-value fields use DuckDB's LIST type, so `list_contains(tags,
--     'discworld')` and `unnest(authors)` work directly.
--   * New tables reach existing databases on their own, because every CREATE
--     is IF NOT EXISTS. New or changed columns on an existing table do not --
--     that needs a SCHEMA_VERSION bump in db.py, and a rebuild.
--   * There are deliberately NO foreign keys: DuckDB 1.5 rejects updating a
--     LIST column on a row a foreign key references, inside a transaction.

-- ============================================================ sync_state

-- Small key/value store: schema version and fingerprint, for now.
CREATE TABLE IF NOT EXISTS sync_state (
    key        VARCHAR PRIMARY KEY,
    value      VARCHAR,
    updated_at TIMESTAMP NOT NULL DEFAULT current_timestamp
);

-- ============================================================ imports

-- One row per source: the file most recently imported from it. Importing a
-- newer export from the same site replaces that site's staging rows.
CREATE TABLE IF NOT EXISTS imports (
    source      VARCHAR PRIMARY KEY,
    file_name   VARCHAR NOT NULL,
    file_sha256 VARCHAR NOT NULL,
    rows        INTEGER NOT NULL,
    imported_at TIMESTAMP NOT NULL DEFAULT current_timestamp
);

-- ============================================================ staging

CREATE TABLE IF NOT EXISTS staging_goodreads (
    row_number                INTEGER PRIMARY KEY,
    goodreads_book_id         BIGINT NOT NULL,
    title                     VARCHAR NOT NULL,
    series                    VARCHAR,
    series_position           DOUBLE,
    authors                   VARCHAR[] NOT NULL,
    contributors              STRUCT(name VARCHAR, role VARCHAR)[] NOT NULL,
    isbn10                    VARCHAR,
    isbn13                    VARCHAR,
    status                    VARCHAR,
    exclusive_shelf           VARCHAR NOT NULL,
    shelves                   VARCHAR[] NOT NULL,
    my_rating                 DOUBLE,
    publisher                 VARCHAR,
    binding                   VARCHAR,
    pages                     INTEGER,
    year_published            INTEGER,
    original_publication_year INTEGER,
    date_added                DATE,
    date_started              DATE,
    date_finished             DATE,
    read_count                INTEGER NOT NULL,
    owned                     BOOLEAN NOT NULL,
    owned_copies              INTEGER NOT NULL,
    review                    VARCHAR,
    review_has_spoilers       BOOLEAN NOT NULL,
    private_notes             VARCHAR
);

CREATE TABLE IF NOT EXISTS staging_storygraph (
    row_number                    INTEGER PRIMARY KEY,
    title                         VARCHAR NOT NULL,
    series                        VARCHAR,
    series_position               DOUBLE,
    authors                       VARCHAR[] NOT NULL,
    contributors                  STRUCT(name VARCHAR, role VARCHAR)[] NOT NULL,
    isbn_or_uid                   VARCHAR,
    isbn10                        VARCHAR,
    isbn13                        VARCHAR,
    format                        VARCHAR,
    status                        VARCHAR,
    read_status                   VARCHAR,
    my_rating                     DOUBLE,
    date_added                    DATE,
    date_started                  DATE,
    date_finished                 DATE,
    reads                         STRUCT(started DATE, finished DATE)[] NOT NULL,
    read_count                    INTEGER,
    moods                         VARCHAR[] NOT NULL,
    pace                          VARCHAR,
    plot_or_character_driven      VARCHAR,
    strong_character_development  VARCHAR,
    loveable_characters           VARCHAR,
    diverse_characters            VARCHAR,
    flawed_characters             VARCHAR,
    content_warnings              VARCHAR[] NOT NULL,
    content_warning_description   VARCHAR,
    tags                          VARCHAR[] NOT NULL,
    owned                         BOOLEAN NOT NULL,
    pages                         INTEGER,
    review                        VARCHAR
);

CREATE TABLE IF NOT EXISTS staging_hardcover (
    row_number           INTEGER PRIMARY KEY,
    hardcover_book_id    BIGINT NOT NULL,
    hardcover_edition_id BIGINT,
    title                VARCHAR NOT NULL,
    series               VARCHAR,
    series_position      DOUBLE,
    authors              VARCHAR[] NOT NULL,
    contributors         STRUCT(name VARCHAR, role VARCHAR)[] NOT NULL,
    isbn10               VARCHAR,
    isbn13               VARCHAR,
    asin                 VARCHAR,
    status               VARCHAR,
    hardcover_status     VARCHAR NOT NULL,
    privacy              VARCHAR,
    media                VARCHAR,
    binding              VARCHAR,
    country_code         VARCHAR,
    language_code        VARCHAR,
    pages                INTEGER,
    duration_seconds     INTEGER,
    publish_date         DATE,
    publisher            VARCHAR,
    genres               VARCHAR[] NOT NULL,
    moods                VARCHAR[] NOT NULL,
    tags                 VARCHAR[] NOT NULL,
    content_warnings     VARCHAR[] NOT NULL,
    lists                VARCHAR[] NOT NULL,
    my_rating            DOUBLE,
    date_added           DATE,
    date_started         DATE,
    date_finished        DATE,
    owned                BOOLEAN NOT NULL,
    compilation          BOOLEAN NOT NULL,
    review               VARCHAR,
    review_has_spoilers  BOOLEAN NOT NULL,
    sponsored_review     BOOLEAN NOT NULL,
    review_date          DATE,
    review_url           VARCHAR,
    private_notes        VARCHAR
);

-- The three side by side, on the columns they share.
CREATE OR REPLACE VIEW staged_books AS
SELECT 'goodreads' AS source, row_number, title, authors, series, series_position,
       isbn13, isbn10, status, my_rating, date_added, date_started, date_finished,
       pages, owned, review
FROM staging_goodreads
UNION ALL BY NAME
SELECT 'storygraph' AS source, row_number, title, authors, series, series_position,
       isbn13, isbn10, status, my_rating, date_added, date_started, date_finished,
       pages, owned, review
FROM staging_storygraph
UNION ALL BY NAME
SELECT 'hardcover' AS source, row_number, title, authors, series, series_position,
       isbn13, isbn10, status, my_rating, date_added, date_started, date_finished,
       pages, owned, review
FROM staging_hardcover;

-- ============================================================ descriptions
--
-- Read back by describe_schema, which is how an agent learns what a column
-- means. Every public table and column needs one; a test enforces it.

COMMENT ON TABLE sync_state IS 'Internal: schema version and fingerprint.';
COMMENT ON COLUMN sync_state.key IS 'Setting name.';
COMMENT ON COLUMN sync_state.value IS 'Setting value.';
COMMENT ON COLUMN sync_state.updated_at IS 'When the setting last changed.';

COMMENT ON TABLE imports IS 'Internal: the export file most recently imported from each site.';
COMMENT ON COLUMN imports.source IS 'The site: goodreads, storygraph or hardcover.';
COMMENT ON COLUMN imports.file_name IS 'Name of the imported file, without its folder.';
COMMENT ON COLUMN imports.file_sha256 IS 'SHA-256 of the file, to tell whether the same export was imported twice.';
COMMENT ON COLUMN imports.rows IS 'Rows read from the file.';
COMMENT ON COLUMN imports.imported_at IS 'When it was imported.';

COMMENT ON TABLE staged_books IS 'Every staged row from all three sites side by side, on the columns they share. One row per row of each export, not per book: a book you track on all three sites appears three times, and a site may list one book more than once, as separate editions. Use source to tell them apart.';
COMMENT ON COLUMN staged_books.source IS 'The site the row came from: goodreads, storygraph or hardcover.';
COMMENT ON COLUMN staged_books.row_number IS 'Row in that site''s export, counting from 1; with source, joins back to the staging table.';
COMMENT ON COLUMN staged_books.title IS 'Title, without the series suffix Goodreads adds.';
COMMENT ON COLUMN staged_books.authors IS 'Authors, in the order the site lists them; contributors such as narrators and translators are left out.';
COMMENT ON COLUMN staged_books.series IS 'Series name, when the site gives one.';
COMMENT ON COLUMN staged_books.series_position IS 'Position in the series, e.g. 4 or 4.5.';
COMMENT ON COLUMN staged_books.isbn13 IS 'ISBN-13 of the edition the site has, as 13 digits. NULL when it has none, as for many ebooks.';
COMMENT ON COLUMN staged_books.isbn10 IS 'ISBN-10 of that edition, when the site gives one.';
COMMENT ON COLUMN staged_books.status IS 'Reading status, the same words for every site: read, reading, paused, want (to read), dnf (did not finish). NULL for a StoryGraph row that only records an extra edition.';
COMMENT ON COLUMN staged_books.my_rating IS 'Your rating out of 5. Goodreads uses whole stars, Hardcover halves and StoryGraph quarters. NULL when unrated.';
COMMENT ON COLUMN staged_books.date_added IS 'When you added the book on that site.';
COMMENT ON COLUMN staged_books.date_started IS 'When you started your most recent read. Goodreads exports never include it.';
COMMENT ON COLUMN staged_books.date_finished IS 'When you finished (or stopped) your most recent read. Goodreads dates can be a day earlier than the other sites for the same read.';
COMMENT ON COLUMN staged_books.pages IS 'Page count of that edition, when the site gives one.';
COMMENT ON COLUMN staged_books.owned IS 'Whether you marked it as owned on that site.';
COMMENT ON COLUMN staged_books.review IS 'Your review on that site, if you wrote one.';

COMMENT ON TABLE staging_goodreads IS 'Your Goodreads export, one row per book on your shelves, as Goodreads gave it. Goodreads exports keep only your most recent finish date and a read count: start dates and earlier reads are not included.';
COMMENT ON COLUMN staging_goodreads.row_number IS 'Row in the export, counting from 1.';
COMMENT ON COLUMN staging_goodreads.goodreads_book_id IS 'Goodreads book id. It identifies an edition, not the work.';
COMMENT ON COLUMN staging_goodreads.title IS 'Title, with the series suffix such as "(Discworld, #4)" moved into series and series_position.';
COMMENT ON COLUMN staging_goodreads.series IS 'Series name, from the title''s suffix.';
COMMENT ON COLUMN staging_goodreads.series_position IS 'Position in the series, from the title''s suffix.';
COMMENT ON COLUMN staging_goodreads.authors IS 'The main author, then any additional authors. Goodreads lists translators and illustrators as additional authors too.';
COMMENT ON COLUMN staging_goodreads.contributors IS 'Every credited person with their role: Author for the main author, NULL for additional authors, since Goodreads gives no roles and they are often translators or illustrators.';
COMMENT ON COLUMN staging_goodreads.isbn10 IS 'ISBN-10, unwrapped from Goodreads'' ="..." quoting. NULL when empty.';
COMMENT ON COLUMN staging_goodreads.isbn13 IS 'ISBN-13, unwrapped from Goodreads'' ="..." quoting. NULL when empty.';
COMMENT ON COLUMN staging_goodreads.status IS 'read, reading or want. Goodreads has no did-not-finish status. A custom exclusive shelf counts as read if the read count is above 0, otherwise want.';
COMMENT ON COLUMN staging_goodreads.exclusive_shelf IS 'The exclusive shelf exactly as exported: read, to-read, currently-reading, or one of your own.';
COMMENT ON COLUMN staging_goodreads.shelves IS 'Every shelf the book is on, your own shelves included.';
COMMENT ON COLUMN staging_goodreads.my_rating IS 'Your rating, 1 to 5 whole stars. NULL when unrated (Goodreads exports 0).';
COMMENT ON COLUMN staging_goodreads.publisher IS 'Publisher of the edition.';
COMMENT ON COLUMN staging_goodreads.binding IS 'Binding of the edition, e.g. Paperback, Hardcover, Kindle Edition.';
COMMENT ON COLUMN staging_goodreads.pages IS 'Page count of the edition.';
COMMENT ON COLUMN staging_goodreads.year_published IS 'Year this edition was published.';
COMMENT ON COLUMN staging_goodreads.original_publication_year IS 'Year the work was first published.';
COMMENT ON COLUMN staging_goodreads.date_added IS 'When you added the book to Goodreads.';
COMMENT ON COLUMN staging_goodreads.date_started IS 'Always NULL: Goodreads does not export start dates. Present so the three staging tables share columns.';
COMMENT ON COLUMN staging_goodreads.date_finished IS 'When you last finished it ("Date Read"). Can be a day earlier than StoryGraph and Hardcover for the same read.';
COMMENT ON COLUMN staging_goodreads.read_count IS 'How many times you have read it.';
COMMENT ON COLUMN staging_goodreads.owned IS 'Whether you own at least one copy.';
COMMENT ON COLUMN staging_goodreads.owned_copies IS 'How many copies you marked as owned.';
COMMENT ON COLUMN staging_goodreads.review IS 'Your review, if you wrote one.';
COMMENT ON COLUMN staging_goodreads.review_has_spoilers IS 'Whether you marked the review as containing spoilers.';
COMMENT ON COLUMN staging_goodreads.private_notes IS 'Your private notes, if any.';

COMMENT ON TABLE staging_storygraph IS 'Your StoryGraph export, as StoryGraph gave it. Mostly one row per book, but a book can have extra rows for other editions you added; those have no status and no reading data.';
COMMENT ON COLUMN staging_storygraph.row_number IS 'Row in the export, counting from 1.';
COMMENT ON COLUMN staging_storygraph.title IS 'Title.';
COMMENT ON COLUMN staging_storygraph.series IS 'Always NULL: StoryGraph does not export series. Present so the three staging tables share columns.';
COMMENT ON COLUMN staging_storygraph.series_position IS 'Always NULL, as for series.';
COMMENT ON COLUMN staging_storygraph.authors IS 'Authors.';
COMMENT ON COLUMN staging_storygraph.contributors IS 'Authors with role Author, then other contributors with the role StoryGraph gives in brackets, such as Narrator or Translator; role is NULL where none is given.';
COMMENT ON COLUMN staging_storygraph.isbn_or_uid IS 'The ISBN/UID column exactly as exported: an ISBN-10, an ISBN-13, or StoryGraph''s own id.';
COMMENT ON COLUMN staging_storygraph.isbn10 IS 'isbn_or_uid when it is an ISBN-10.';
COMMENT ON COLUMN staging_storygraph.isbn13 IS 'isbn_or_uid when it is an ISBN-13.';
COMMENT ON COLUMN staging_storygraph.format IS 'Format of the edition: paperback, hardcover, digital or audio.';
COMMENT ON COLUMN staging_storygraph.status IS 'read, reading, paused, want or dnf. NULL for a row that only records an extra edition.';
COMMENT ON COLUMN staging_storygraph.read_status IS 'The read status exactly as exported, e.g. to-read, did-not-finish.';
COMMENT ON COLUMN staging_storygraph.my_rating IS 'Your rating out of 5, in quarter stars. NULL when unrated.';
COMMENT ON COLUMN staging_storygraph.date_added IS 'When you added the book to StoryGraph.';
COMMENT ON COLUMN staging_storygraph.date_started IS 'When you started your most recent read, if you recorded it.';
COMMENT ON COLUMN staging_storygraph.date_finished IS 'When you finished or stopped your most recent read.';
COMMENT ON COLUMN staging_storygraph.reads IS 'Every read StoryGraph recorded, oldest first, each with a start date (often NULL) and a finish date.';
COMMENT ON COLUMN staging_storygraph.read_count IS 'How many times you have read it.';
COMMENT ON COLUMN staging_storygraph.moods IS 'Moods you chose in your review, e.g. adventurous, funny.';
COMMENT ON COLUMN staging_storygraph.pace IS 'Pace you chose in your review: slow, medium or fast.';
COMMENT ON COLUMN staging_storygraph.plot_or_character_driven IS 'Your answer to "Character- or Plot-Driven?": Plot, Character or A mix.';
COMMENT ON COLUMN staging_storygraph.strong_character_development IS 'Your answer to "Strong Character Development?", e.g. Yes, It''s complicated.';
COMMENT ON COLUMN staging_storygraph.loveable_characters IS 'Your answer to "Loveable Characters?".';
COMMENT ON COLUMN staging_storygraph.diverse_characters IS 'Your answer to "Diverse Characters?".';
COMMENT ON COLUMN staging_storygraph.flawed_characters IS 'Your answer to "Flawed Characters?".';
COMMENT ON COLUMN staging_storygraph.content_warnings IS 'Content warnings you recorded.';
COMMENT ON COLUMN staging_storygraph.content_warning_description IS 'Your free-text description of content warnings.';
COMMENT ON COLUMN staging_storygraph.tags IS 'Your tags.';
COMMENT ON COLUMN staging_storygraph.owned IS 'Whether you marked it as owned.';
COMMENT ON COLUMN staging_storygraph.pages IS 'Always NULL: StoryGraph does not export page counts. Present so the three staging tables share columns.';
COMMENT ON COLUMN staging_storygraph.review IS 'Your review, if you wrote one.';

COMMENT ON TABLE staging_hardcover IS 'Your Hardcover export (Hardcover''s own CSV format), one row per book in your library. It holds one read per book; earlier reads need the Hardcover API.';
COMMENT ON COLUMN staging_hardcover.row_number IS 'Row in the export, counting from 1.';
COMMENT ON COLUMN staging_hardcover.hardcover_book_id IS 'Hardcover book id. It identifies the work, across editions.';
COMMENT ON COLUMN staging_hardcover.hardcover_edition_id IS 'Hardcover edition id: the edition you chose.';
COMMENT ON COLUMN staging_hardcover.title IS 'Title.';
COMMENT ON COLUMN staging_hardcover.series IS 'Series name.';
COMMENT ON COLUMN staging_hardcover.series_position IS 'Position in the series.';
COMMENT ON COLUMN staging_hardcover.authors IS 'Authors: credited people with no role given. Some comics have none.';
COMMENT ON COLUMN staging_hardcover.contributors IS 'Every credited person, with the role Hardcover gives in brackets, such as Narrator, Foreword or Editor; Author where none is given.';
COMMENT ON COLUMN staging_hardcover.isbn10 IS 'ISBN-10 of the edition.';
COMMENT ON COLUMN staging_hardcover.isbn13 IS 'ISBN-13 of the edition.';
COMMENT ON COLUMN staging_hardcover.asin IS 'Amazon ASIN of the edition, for ebooks and audiobooks.';
COMMENT ON COLUMN staging_hardcover.status IS 'read, reading, paused, want or dnf.';
COMMENT ON COLUMN staging_hardcover.hardcover_status IS 'The status exactly as exported, e.g. Want to Read, Did Not Finish.';
COMMENT ON COLUMN staging_hardcover.privacy IS 'Who can see this book in your library on Hardcover, e.g. Public.';
COMMENT ON COLUMN staging_hardcover.media IS 'Kind of edition: Book, Ebook or Audio.';
COMMENT ON COLUMN staging_hardcover.binding IS 'Binding of the edition, when Hardcover has one.';
COMMENT ON COLUMN staging_hardcover.country_code IS 'Country of the edition, e.g. us, gb.';
COMMENT ON COLUMN staging_hardcover.language_code IS 'Language of the edition, e.g. en, es.';
COMMENT ON COLUMN staging_hardcover.pages IS 'Page count of the edition.';
COMMENT ON COLUMN staging_hardcover.duration_seconds IS 'Length of an audiobook edition, in seconds.';
COMMENT ON COLUMN staging_hardcover.publish_date IS 'Publication date of the edition. Often only the year is known, stored as 1 January.';
COMMENT ON COLUMN staging_hardcover.publisher IS 'Publisher of the edition.';
COMMENT ON COLUMN staging_hardcover.genres IS 'Genres you gave the book on Hardcover (not the community''s).';
COMMENT ON COLUMN staging_hardcover.moods IS 'Moods you gave the book on Hardcover.';
COMMENT ON COLUMN staging_hardcover.tags IS 'Tags you gave the book on Hardcover.';
COMMENT ON COLUMN staging_hardcover.content_warnings IS 'Content warnings you gave the book on Hardcover.';
COMMENT ON COLUMN staging_hardcover.lists IS 'Your Hardcover lists the book is on.';
COMMENT ON COLUMN staging_hardcover.my_rating IS 'Your rating out of 5, in half stars. NULL when unrated.';
COMMENT ON COLUMN staging_hardcover.date_added IS 'When you added the book to Hardcover.';
COMMENT ON COLUMN staging_hardcover.date_started IS 'When you started your most recent read, if you recorded it.';
COMMENT ON COLUMN staging_hardcover.date_finished IS 'When you finished or stopped your most recent read.';
COMMENT ON COLUMN staging_hardcover.owned IS 'Whether you marked it as owned.';
COMMENT ON COLUMN staging_hardcover.compilation IS 'Whether Hardcover treats the book as a compilation of others.';
COMMENT ON COLUMN staging_hardcover.review IS 'Your review, as plain text.';
COMMENT ON COLUMN staging_hardcover.review_has_spoilers IS 'Whether you marked the review as containing spoilers.';
COMMENT ON COLUMN staging_hardcover.sponsored_review IS 'Whether you marked the review as sponsored.';
COMMENT ON COLUMN staging_hardcover.review_date IS 'When the review was written.';
COMMENT ON COLUMN staging_hardcover.review_url IS 'Link to the review elsewhere, if you gave one.';
COMMENT ON COLUMN staging_hardcover.private_notes IS 'Your private notes, if any.';
