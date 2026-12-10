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

-- Every read Hardcover's API records, one row each, written by sync. The
-- export holds only one read per book; when this table has reads for a
-- book, the merge uses them instead of the export's single pair of dates.
-- An import of a Hardcover export empties it, since the export replaces
-- what sync fetched.
CREATE TABLE IF NOT EXISTS staging_hardcover_reads (
    read_id              BIGINT PRIMARY KEY,
    hardcover_book_id    BIGINT NOT NULL,
    hardcover_edition_id BIGINT,
    started              DATE,
    finished             DATE,
    paused               DATE,
    progress             DOUBLE,
    progress_pages       INTEGER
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

-- ============================================================ identity
--
-- Which book is each staged row? The three sites often track different
-- editions, so their ISBNs rarely agree, but Hardcover knows which editions
-- belong to which book. Lookups are cached by what was looked up -- an ISBN,
-- or a title and author -- never by row: a re-import renumbers the rows, and
-- the answers must survive it. `book_identity` joins the two back together,
-- so it always reflects the latest import with no further lookups.

-- Lower-case letters and digits only, in any alphabet, accents removed.
CREATE OR REPLACE MACRO ook_text_key(t) AS
    regexp_replace(lower(strip_accents(coalesce(t, ''))), '[^\p{L}\p{N}]', '', 'g');

-- The last word of a name that is not a generational suffix, as a text
-- key: one site writes "Kurt Vonnegut Jr.", another "Kurt Vonnegut".
-- Mirrors resolve.surname, which a test checks.
CREATE OR REPLACE MACRO ook_surname(name) AS
    coalesce(list_last(list_filter(
        list_transform(string_split(replace(coalesce(name, ''), ',', ' '), ' '),
                       lambda part: ook_text_key(part)),
        lambda key: key <> '' AND key NOT IN ('jr', 'sr', 'ii', 'iii', 'iv'))), '');

-- A book's title and its first author's surname, as one cache key.
CREATE OR REPLACE MACRO ook_lookup_key(title, authors) AS
    ook_text_key(title) || '|' || ook_surname(authors[1]);

CREATE TABLE IF NOT EXISTS isbn_lookups (
    isbn                 VARCHAR PRIMARY KEY,
    hardcover_book_id    BIGINT,
    hardcover_edition_id BIGINT,
    looked_up_at         TIMESTAMP NOT NULL DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS title_lookups (
    lookup_key          VARCHAR PRIMARY KEY,
    title               VARCHAR NOT NULL,
    author              VARCHAR,
    method              VARCHAR NOT NULL,
    hardcover_book_id   BIGINT,
    hardcover_title     VARCHAR,
    openlibrary_work_id VARCHAR,
    openlibrary_title   VARCHAR,
    looked_up_at        TIMESTAMP NOT NULL DEFAULT current_timestamp
);

-- Rows matched, by title and author, to a book in your own Hardcover
-- library. Rebuilt from staging_hardcover after every import and every
-- resolve, with no network: it is derived, not looked up.
CREATE TABLE IF NOT EXISTS hardcover_library_matches (
    lookup_key        VARCHAR PRIMARY KEY,
    hardcover_book_id BIGINT NOT NULL,
    hardcover_title   VARCHAR NOT NULL
);

CREATE OR REPLACE VIEW book_identity AS
WITH staged AS (
    SELECT source, row_number, title, authors, isbn13, isbn10,
           ook_lookup_key(title, authors) AS lookup_key
    FROM staged_books
),
placed AS (
    SELECT
        s.*,
        h.hardcover_book_id   AS export_book,
        h.hardcover_edition_id AS export_edition,
        m.hardcover_book_id   AS library_book,
        coalesce(i13.hardcover_book_id, i10.hardcover_book_id) AS isbn_book,
        CASE WHEN i13.hardcover_book_id IS NOT NULL THEN i13.hardcover_edition_id
             ELSE i10.hardcover_edition_id END AS isbn_edition,
        t.hardcover_book_id   AS title_book,
        t.openlibrary_work_id,
        t.method              AS title_method
    FROM staged s
    LEFT JOIN staging_hardcover h ON s.source = 'hardcover' AND h.row_number = s.row_number
    LEFT JOIN hardcover_library_matches m ON s.source <> 'hardcover' AND m.lookup_key = s.lookup_key
    LEFT JOIN isbn_lookups i13 ON i13.isbn = s.isbn13
    LEFT JOIN isbn_lookups i10 ON i10.isbn = s.isbn10
    LEFT JOIN title_lookups t ON t.lookup_key = s.lookup_key
),
chosen AS (
    SELECT *,
        CASE WHEN source = 'hardcover' THEN export_book
             ELSE coalesce(library_book, isbn_book, title_book) END AS book
    FROM placed
)
SELECT
    source,
    row_number,
    title,
    authors[1] AS author,
    book AS hardcover_book_id,
    CASE WHEN source = 'hardcover' THEN export_edition
         WHEN isbn_book = book THEN isbn_edition
    END AS hardcover_edition_id,
    openlibrary_work_id,
    CASE
        WHEN source = 'hardcover' THEN 'hardcover_export'
        WHEN library_book IS NOT NULL THEN 'hardcover_library'
        WHEN isbn_book IS NOT NULL THEN 'isbn'
        WHEN title_method IS NOT NULL THEN title_method
        ELSE 'pending'
    END AS method,
    lookup_key
FROM chosen;

-- ============================================================ metadata
--
-- What Hardcover says about each book and edition, cached by id so enrich
-- asks only about what is new. `found` is false for an id Hardcover no
-- longer has. A thin record -- one of Hardcover's duplicates, with no
-- cover or credits -- borrows from a fuller record of the same book, and
-- Open Library fills what is still missing: metadata_fallbacks records both.

CREATE TABLE IF NOT EXISTS hardcover_books (
    hardcover_book_id BIGINT PRIMARY KEY,
    found             BOOLEAN NOT NULL,
    slug              VARCHAR,
    title             VARCHAR,
    subtitle          VARCHAR,
    description       VARCHAR,
    release_date      DATE,
    release_year      INTEGER,
    pages             INTEGER,
    rating            DOUBLE,
    ratings_count     INTEGER,
    users_count       INTEGER,
    users_read_count  INTEGER,
    cover_url         VARCHAR,
    cover_color       VARCHAR,
    genres            VARCHAR[],
    moods             VARCHAR[],
    tags              VARCHAR[],
    content_warnings  VARCHAR[],
    series            STRUCT(series_id BIGINT, name VARCHAR, position DOUBLE)[],
    contributors      STRUCT(author_id BIGINT, name VARCHAR, role VARCHAR)[],
    fetched_at        TIMESTAMP NOT NULL DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS hardcover_editions (
    hardcover_edition_id BIGINT PRIMARY KEY,
    found                BOOLEAN NOT NULL,
    hardcover_book_id    BIGINT,
    title                VARCHAR,
    subtitle             VARCHAR,
    isbn13               VARCHAR,
    isbn10               VARCHAR,
    asin                 VARCHAR,
    edition_format       VARCHAR,
    reading_format       VARCHAR,
    pages                INTEGER,
    audio_seconds        INTEGER,
    release_date         DATE,
    publisher            VARCHAR,
    language             VARCHAR,
    language_code        VARCHAR,
    country              VARCHAR,
    cover_url            VARCHAR,
    fetched_at           TIMESTAMP NOT NULL DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS metadata_fallbacks (
    hardcover_book_id       BIGINT PRIMARY KEY,
    donor_book_id           BIGINT,
    openlibrary_work_id     VARCHAR,
    openlibrary_cover_url   VARCHAR,
    openlibrary_description VARCHAR,
    checked_at              TIMESTAMP NOT NULL DEFAULT current_timestamp
);

-- Every series a library book belongs to, with every book Hardcover lists
-- in it: duplicates, translations and short stories included, as Hardcover
-- lists them. Which entry is the series' book at each position is decided
-- when it is read (by the series command), so the rule can change without
-- fetching again. Refetched by enrich after SERIES_MAX_AGE_DAYS, since
-- series grow.
CREATE TABLE IF NOT EXISTS hardcover_series (
    series_id           BIGINT PRIMARY KEY,
    found               BOOLEAN NOT NULL,
    name                VARCHAR,
    books_count         INTEGER,
    primary_books_count INTEGER,
    is_completed        BOOLEAN,
    fetched_at          TIMESTAMP NOT NULL DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS hardcover_series_books (
    series_id         BIGINT NOT NULL,
    hardcover_book_id BIGINT NOT NULL,
    position          DOUBLE,
    title             VARCHAR,
    release_date      DATE,
    release_year      INTEGER,
    users_count       INTEGER NOT NULL,
    featured          BOOLEAN NOT NULL,
    compilation       BOOLEAN NOT NULL,
    canonical_id      BIGINT
);

-- ============================================================ corrections
--
-- Fixes the user has made in ook to what the sites say: a book's status or
-- rating, or the edition of a read. Kept apart from everything derived, so
-- re-imports and syncs never touch them, and applied by the merge on top of
-- its rules. One correction per book, field and read.

CREATE TABLE IF NOT EXISTS corrections (
    correction_key VARCHAR PRIMARY KEY,
    book_id        BIGINT NOT NULL,
    field          VARCHAR NOT NULL,
    read_finished  DATE,
    value          VARCHAR,
    note           VARCHAR,
    created_at     TIMESTAMP NOT NULL DEFAULT current_timestamp
);

-- ============================================================ library
--
-- The merged library: what the staged rows from all three sites add up to.
-- Rebuilt whole by `merge`, with no network, after every ingest, resolve and
-- enrich -- so these are derived, and never edited in place. Keyed by
-- book_id: the Hardcover book id, or for the rare book Hardcover does not
-- have, a stable negative id made from its title and author.

CREATE TABLE IF NOT EXISTS books (
    book_id             BIGINT PRIMARY KEY,
    hardcover_book_id   BIGINT,
    openlibrary_work_id VARCHAR,
    title               VARCHAR NOT NULL,
    subtitle            VARCHAR,
    authors             VARCHAR[] NOT NULL,
    status              VARCHAR NOT NULL,
    my_rating           DOUBLE,
    my_rating_source    VARCHAR,
    goodreads_rating    DOUBLE,
    storygraph_rating   DOUBLE,
    hardcover_rating    DOUBLE,
    goodreads_status    VARCHAR,
    storygraph_status   VARCHAR,
    hardcover_status    VARCHAR,
    read_count          INTEGER NOT NULL,
    first_finished      DATE,
    last_finished       DATE,
    date_added          DATE,
    owned               BOOLEAN NOT NULL,
    sources             VARCHAR[] NOT NULL,
    my_review           VARCHAR,
    description         VARCHAR,
    description_source  VARCHAR,
    release_date        DATE,
    release_year        INTEGER,
    pages               INTEGER,
    community_rating    DOUBLE,
    community_ratings   INTEGER,
    readers             INTEGER,
    genres              VARCHAR[] NOT NULL,
    moods               VARCHAR[] NOT NULL,
    content_warnings    VARCHAR[] NOT NULL,
    tags                VARCHAR[] NOT NULL,
    series              VARCHAR,
    series_position     DOUBLE,
    cover_url           VARCHAR,
    cover_color         VARCHAR,
    cover_source        VARCHAR,
    hardcover_url       VARCHAR,
    metadata_source     VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS reads (
    book_id              BIGINT NOT NULL,
    read_number          INTEGER NOT NULL,
    status               VARCHAR NOT NULL,
    started              DATE,
    finished             DATE,
    hardcover_edition_id BIGINT,
    sources              VARCHAR[] NOT NULL,
    edition_named_by     VARCHAR[] NOT NULL,
    PRIMARY KEY (book_id, read_number)
);

CREATE TABLE IF NOT EXISTS editions (
    hardcover_edition_id BIGINT PRIMARY KEY,
    book_id              BIGINT NOT NULL,
    title                VARCHAR,
    isbn13               VARCHAR,
    isbn10               VARCHAR,
    asin                 VARCHAR,
    edition_format       VARCHAR,
    reading_format       VARCHAR,
    pages                INTEGER,
    audio_seconds        INTEGER,
    release_date         DATE,
    publisher            VARCHAR,
    language             VARCHAR,
    country              VARCHAR,
    cover_url            VARCHAR,
    times_read           INTEGER NOT NULL,
    owned                BOOLEAN NOT NULL,
    sources              VARCHAR[] NOT NULL
);

CREATE TABLE IF NOT EXISTS book_contributors (
    book_id             BIGINT NOT NULL,
    position            INTEGER NOT NULL,
    name                VARCHAR NOT NULL,
    role                VARCHAR NOT NULL,
    hardcover_author_id BIGINT,
    PRIMARY KEY (book_id, position)
);

CREATE TABLE IF NOT EXISTS book_series (
    book_id             BIGINT NOT NULL,
    series              VARCHAR NOT NULL,
    position            DOUBLE,
    hardcover_series_id BIGINT
);

-- Shelves: Goodreads shelves, StoryGraph tags and Hardcover lists, as one.
-- The same shelf on several sites is one row, matched on letters and digits
-- alone, so "murder-mysteries" and "Murder Mysteries" are one shelf.
CREATE TABLE IF NOT EXISTS book_shelves (
    book_id   BIGINT NOT NULL,
    shelf     VARCHAR NOT NULL,
    shelf_key VARCHAR NOT NULL,
    sources   VARCHAR[] NOT NULL,
    PRIMARY KEY (book_id, shelf_key)
);

-- What the reader recorded about a book, as opposed to the community's
-- genres and moods on books: StoryGraph's review questions, and moods and
-- content warnings tagged on either site.
CREATE TABLE IF NOT EXISTS my_impressions (
    book_id                      BIGINT PRIMARY KEY,
    moods                        VARCHAR[] NOT NULL,
    pace                         VARCHAR,
    plot_or_character_driven     VARCHAR,
    strong_character_development VARCHAR,
    loveable_characters          VARCHAR,
    diverse_characters           VARCHAR,
    flawed_characters            VARCHAR,
    content_warnings             VARCHAR[] NOT NULL,
    sources                      VARCHAR[] NOT NULL
);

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

COMMENT ON TABLE book_identity IS 'Which book each staged row is: one row per row of staged_books, with the Hardcover book it was matched to. Rows from different sites with the same hardcover_book_id are the same book, often in different editions. Filled in by resolve; method says how each row was placed.';
COMMENT ON COLUMN book_identity.source IS 'The site the row came from: goodreads, storygraph or hardcover.';
COMMENT ON COLUMN book_identity.row_number IS 'Row in that site''s export; with source, joins to staged_books and the staging tables.';
COMMENT ON COLUMN book_identity.title IS 'Title as that site gives it.';
COMMENT ON COLUMN book_identity.author IS 'First author as that site gives it.';
COMMENT ON COLUMN book_identity.hardcover_book_id IS 'Hardcover book id: the work, across all its editions. NULL when the row could not be placed on Hardcover.';
COMMENT ON COLUMN book_identity.hardcover_edition_id IS 'Hardcover edition id, when the row came from Hardcover, or its ISBN names an edition of the chosen book.';
COMMENT ON COLUMN book_identity.openlibrary_work_id IS 'Open Library work id, e.g. OL453662W, when Open Library was asked.';
COMMENT ON COLUMN book_identity.method IS 'How the row was placed, most certain first: hardcover_export (a Hardcover row), hardcover_library (its title and author match a book in your own Hardcover library), isbn (its ISBN is a Hardcover edition), search (Hardcover search by title and author), open_library (Open Library found the work, and one of its ISBNs is on Hardcover), open_library_only (Open Library found it, Hardcover does not have it), not_found (nobody could place it), pending (not looked up yet: run resolve).';
COMMENT ON COLUMN book_identity.lookup_key IS 'Normalised title and first author''s surname, the key title lookups are cached under.';

COMMENT ON TABLE isbn_lookups IS 'Internal: every ISBN asked of Hardcover, and the edition it named. NULL ids mean Hardcover does not know the ISBN.';
COMMENT ON COLUMN isbn_lookups.isbn IS 'The ISBN-10 or ISBN-13 looked up.';
COMMENT ON COLUMN isbn_lookups.hardcover_book_id IS 'The book that edition belongs to, or NULL if Hardcover has no such ISBN.';
COMMENT ON COLUMN isbn_lookups.hardcover_edition_id IS 'The edition with that ISBN.';
COMMENT ON COLUMN isbn_lookups.looked_up_at IS 'When Hardcover was asked.';

COMMENT ON TABLE title_lookups IS 'Internal: every title and author searched for, on Hardcover and then Open Library, and what was decided.';
COMMENT ON COLUMN title_lookups.lookup_key IS 'Normalised title and first author''s surname.';
COMMENT ON COLUMN title_lookups.title IS 'The title searched for.';
COMMENT ON COLUMN title_lookups.author IS 'The author searched for.';
COMMENT ON COLUMN title_lookups.method IS 'search, open_library, open_library_only or not_found; see book_identity.method.';
COMMENT ON COLUMN title_lookups.hardcover_book_id IS 'The Hardcover book chosen, if any.';
COMMENT ON COLUMN title_lookups.hardcover_title IS 'That book''s title on Hardcover, to check the match by eye.';
COMMENT ON COLUMN title_lookups.openlibrary_work_id IS 'The Open Library work chosen, if Open Library was asked and found one.';
COMMENT ON COLUMN title_lookups.openlibrary_title IS 'That work''s title on Open Library.';
COMMENT ON COLUMN title_lookups.looked_up_at IS 'When the search ran.';

COMMENT ON TABLE hardcover_library_matches IS 'Internal: rows from Goodreads and StoryGraph whose title and author match exactly one book in your own Hardcover library, by lookup key. Rebuilt after every import and resolve.';
COMMENT ON COLUMN hardcover_library_matches.lookup_key IS 'Normalised title and first author''s surname.';
COMMENT ON COLUMN hardcover_library_matches.hardcover_book_id IS 'The book in your Hardcover library it matches.';
COMMENT ON COLUMN hardcover_library_matches.hardcover_title IS 'That book''s title in your Hardcover library.';

COMMENT ON TABLE hardcover_books IS 'Internal: Hardcover''s metadata for each book, cached by id. Merged into books.';
COMMENT ON COLUMN hardcover_books.hardcover_book_id IS 'Hardcover book id.';
COMMENT ON COLUMN hardcover_books.found IS 'False if Hardcover no longer has this id.';
COMMENT ON COLUMN hardcover_books.slug IS 'The book''s slug on hardcover.app.';
COMMENT ON COLUMN hardcover_books.title IS 'Title.';
COMMENT ON COLUMN hardcover_books.subtitle IS 'Subtitle.';
COMMENT ON COLUMN hardcover_books.description IS 'Description.';
COMMENT ON COLUMN hardcover_books.release_date IS 'First release date.';
COMMENT ON COLUMN hardcover_books.release_year IS 'First release year.';
COMMENT ON COLUMN hardcover_books.pages IS 'Typical page count.';
COMMENT ON COLUMN hardcover_books.rating IS 'Average rating from Hardcover readers, out of 5.';
COMMENT ON COLUMN hardcover_books.ratings_count IS 'How many Hardcover readers rated it.';
COMMENT ON COLUMN hardcover_books.users_count IS 'How many Hardcover readers have it in their library.';
COMMENT ON COLUMN hardcover_books.users_read_count IS 'How many Hardcover readers have read it.';
COMMENT ON COLUMN hardcover_books.cover_url IS 'Cover image URL.';
COMMENT ON COLUMN hardcover_books.cover_color IS 'The cover''s dominant colour, as a hex code.';
COMMENT ON COLUMN hardcover_books.genres IS 'Community genres, most used first.';
COMMENT ON COLUMN hardcover_books.moods IS 'Community moods, most used first.';
COMMENT ON COLUMN hardcover_books.tags IS 'Other community tags, most used first.';
COMMENT ON COLUMN hardcover_books.content_warnings IS 'Community content warnings, most used first.';
COMMENT ON COLUMN hardcover_books.series IS 'Every series the book belongs to, with its position.';
COMMENT ON COLUMN hardcover_books.contributors IS 'Everyone credited, with their role, in Hardcover''s order.';
COMMENT ON COLUMN hardcover_books.fetched_at IS 'When this was fetched.';

COMMENT ON TABLE hardcover_editions IS 'Internal: Hardcover''s metadata for each edition, cached by id. Merged into editions.';
COMMENT ON COLUMN hardcover_editions.hardcover_edition_id IS 'Hardcover edition id.';
COMMENT ON COLUMN hardcover_editions.found IS 'False if Hardcover no longer has this id.';
COMMENT ON COLUMN hardcover_editions.hardcover_book_id IS 'The book it is an edition of.';
COMMENT ON COLUMN hardcover_editions.title IS 'Title of this edition.';
COMMENT ON COLUMN hardcover_editions.subtitle IS 'Subtitle of this edition.';
COMMENT ON COLUMN hardcover_editions.isbn13 IS 'ISBN-13.';
COMMENT ON COLUMN hardcover_editions.isbn10 IS 'ISBN-10.';
COMMENT ON COLUMN hardcover_editions.asin IS 'Amazon ASIN.';
COMMENT ON COLUMN hardcover_editions.edition_format IS 'Format as the publisher describes it, e.g. Mass Market Paperback, Kindle.';
COMMENT ON COLUMN hardcover_editions.reading_format IS 'How it is read: Read (print), Ebook or Listened (audio).';
COMMENT ON COLUMN hardcover_editions.pages IS 'Page count.';
COMMENT ON COLUMN hardcover_editions.audio_seconds IS 'Length of an audiobook, in seconds.';
COMMENT ON COLUMN hardcover_editions.release_date IS 'Release date of this edition.';
COMMENT ON COLUMN hardcover_editions.publisher IS 'Publisher.';
COMMENT ON COLUMN hardcover_editions.language IS 'Language, e.g. English.';
COMMENT ON COLUMN hardcover_editions.language_code IS 'Two-letter language code, e.g. en.';
COMMENT ON COLUMN hardcover_editions.country IS 'Country of publication.';
COMMENT ON COLUMN hardcover_editions.cover_url IS 'This edition''s cover image URL.';
COMMENT ON COLUMN hardcover_editions.fetched_at IS 'When this was fetched.';

COMMENT ON TABLE metadata_fallbacks IS 'Internal: for books whose Hardcover record lacks a cover, credits or description, the fuller Hardcover record and Open Library work used to fill the gaps.';
COMMENT ON COLUMN metadata_fallbacks.hardcover_book_id IS 'The book with gaps.';
COMMENT ON COLUMN metadata_fallbacks.donor_book_id IS 'Another Hardcover record of the same title and author, with more filled in; NULL if none was found.';
COMMENT ON COLUMN metadata_fallbacks.openlibrary_work_id IS 'The Open Library work matched, if Open Library was asked.';
COMMENT ON COLUMN metadata_fallbacks.openlibrary_cover_url IS 'Open Library''s cover image URL.';
COMMENT ON COLUMN metadata_fallbacks.openlibrary_description IS 'Open Library''s description.';
COMMENT ON COLUMN metadata_fallbacks.checked_at IS 'When the fallbacks were looked for.';

COMMENT ON TABLE hardcover_series IS 'Internal: each series a library book belongs to, as Hardcover describes it, cached by id and refetched by enrich once a month. Its books are in hardcover_series_books.';
COMMENT ON COLUMN hardcover_series.series_id IS 'Hardcover series id; book_series.hardcover_series_id.';
COMMENT ON COLUMN hardcover_series.found IS 'False if Hardcover no longer has this id.';
COMMENT ON COLUMN hardcover_series.name IS 'The series'' name.';
COMMENT ON COLUMN hardcover_series.books_count IS 'Books Hardcover counts in the series, novellas and short stories included.';
COMMENT ON COLUMN hardcover_series.primary_books_count IS 'Of those, the main books: the ones at whole-number positions.';
COMMENT ON COLUMN hardcover_series.is_completed IS 'True if Hardcover says the series is finished; NULL if it does not say.';
COMMENT ON COLUMN hardcover_series.fetched_at IS 'When it was fetched.';

COMMENT ON TABLE hardcover_series_books IS 'Internal: every book Hardcover lists in each series in hardcover_series, as it lists them: several records may share a position (translations, duplicates), and positions such as 1.5 are novellas or short stories. The series command picks one book per whole-number position.';
COMMENT ON COLUMN hardcover_series_books.series_id IS 'The series; hardcover_series.series_id.';
COMMENT ON COLUMN hardcover_series_books.hardcover_book_id IS 'The Hardcover book listed; may be a duplicate record of a library book.';
COMMENT ON COLUMN hardcover_series_books.position IS 'Its place in the series; NULL if unnumbered. Whole numbers are the main books.';
COMMENT ON COLUMN hardcover_series_books.title IS 'Its title on Hardcover.';
COMMENT ON COLUMN hardcover_series_books.release_date IS 'When it was or will be published; NULL if unknown, as for an unannounced book.';
COMMENT ON COLUMN hardcover_series_books.release_year IS 'Its year of publication, when the date is not known.';
COMMENT ON COLUMN hardcover_series_books.users_count IS 'Hardcover users with it in their library: the real book at a position has by far the most.';
COMMENT ON COLUMN hardcover_series_books.featured IS 'True if this is the series Hardcover shows the book under.';
COMMENT ON COLUMN hardcover_series_books.compilation IS 'True for an omnibus or box set of other books in the series.';
COMMENT ON COLUMN hardcover_series_books.canonical_id IS 'For a duplicate record, the Hardcover book it duplicates; NULL for a canonical record.';

COMMENT ON TABLE books IS 'Your library: one row per book (the work, across editions and sites), merged from Goodreads, StoryGraph and Hardcover, with Hardcover''s metadata. Each read is in reads; the edition read is in editions; people in book_contributors; series in book_series. Rebuilt by merge.';
COMMENT ON COLUMN books.book_id IS 'Primary key: the Hardcover book id, or a negative id for a book Hardcover does not have. Joins to reads, editions, book_contributors and book_series.';
COMMENT ON COLUMN books.hardcover_book_id IS 'Hardcover book id; NULL for a book Hardcover does not have.';
COMMENT ON COLUMN books.openlibrary_work_id IS 'Open Library work id, when known.';
COMMENT ON COLUMN books.title IS 'Title, from Hardcover when enriched, otherwise from the sites.';
COMMENT ON COLUMN books.subtitle IS 'Subtitle.';
COMMENT ON COLUMN books.authors IS 'Authors, in credit order. Illustrators, translators, narrators and others are in book_contributors.';
COMMENT ON COLUMN books.status IS 'Your status, merged: read, reading, paused, want (to read) or dnf (did not finish). The furthest along across the sites wins, except that a dnf on StoryGraph or Hardcover beats a Goodreads read, since Goodreads has no dnf.';
COMMENT ON COLUMN books.my_rating IS 'Your rating out of 5, from the first site in OOK_RATING_PRIORITY that has one. NULL if unrated everywhere.';
COMMENT ON COLUMN books.my_rating_source IS 'The site my_rating came from, or correction when you corrected it.';
COMMENT ON COLUMN books.goodreads_rating IS 'Your Goodreads rating (whole stars).';
COMMENT ON COLUMN books.storygraph_rating IS 'Your StoryGraph rating (quarter stars).';
COMMENT ON COLUMN books.hardcover_rating IS 'Your Hardcover rating (half stars).';
COMMENT ON COLUMN books.goodreads_status IS 'Your status on Goodreads; NULL if not there.';
COMMENT ON COLUMN books.storygraph_status IS 'Your status on StoryGraph; NULL if not there.';
COMMENT ON COLUMN books.hardcover_status IS 'Your status on Hardcover; NULL if not there.';
COMMENT ON COLUMN books.read_count IS 'Times read, finished or abandoned: the rows for it in reads, not counting one in progress.';
COMMENT ON COLUMN books.first_finished IS 'When you first finished (or stopped) it.';
COMMENT ON COLUMN books.last_finished IS 'When you last finished (or stopped) it.';
COMMENT ON COLUMN books.date_added IS 'When you first added it on any site.';
COMMENT ON COLUMN books.owned IS 'Whether any site has it marked as owned.';
COMMENT ON COLUMN books.sources IS 'The sites it is on: goodreads, storygraph, hardcover.';
COMMENT ON COLUMN books.my_review IS 'Your review, from the first site in OOK_RATING_PRIORITY that has one.';
COMMENT ON COLUMN books.description IS 'Description of the book.';
COMMENT ON COLUMN books.description_source IS 'Where the description came from: hardcover, hardcover_duplicate (a fuller Hardcover record of the same book) or open_library.';
COMMENT ON COLUMN books.release_date IS 'First release date.';
COMMENT ON COLUMN books.release_year IS 'First release year.';
COMMENT ON COLUMN books.pages IS 'Typical page count. The edition you read may differ: see editions.pages.';
COMMENT ON COLUMN books.community_rating IS 'Average rating from Hardcover readers, out of 5.';
COMMENT ON COLUMN books.community_ratings IS 'How many Hardcover readers rated it.';
COMMENT ON COLUMN books.readers IS 'How many Hardcover readers have it in their library: a measure of popularity.';
COMMENT ON COLUMN books.genres IS 'Community genres from Hardcover, most used first, e.g. Fantasy.';
COMMENT ON COLUMN books.moods IS 'Community moods from Hardcover, most used first, e.g. funny.';
COMMENT ON COLUMN books.content_warnings IS 'Community content warnings from Hardcover.';
COMMENT ON COLUMN books.tags IS 'Other community tags from Hardcover.';
COMMENT ON COLUMN books.series IS 'The main series it belongs to; every series is in book_series.';
COMMENT ON COLUMN books.series_position IS 'Its position in that series, e.g. 4 or 4.5.';
COMMENT ON COLUMN books.cover_url IS 'Cover image URL.';
COMMENT ON COLUMN books.cover_color IS 'The cover''s dominant colour, as a hex code.';
COMMENT ON COLUMN books.cover_source IS 'Where the cover came from: hardcover, edition (the edition you read), hardcover_duplicate or open_library.';
COMMENT ON COLUMN books.hardcover_url IS 'The book''s page on hardcover.app.';
COMMENT ON COLUMN books.metadata_source IS 'hardcover if enriched from the book''s own Hardcover record, hardcover_duplicate if mostly from a fuller record of the same book, sites if not enriched (run enrich).';

COMMENT ON TABLE reads IS 'One row per time you read a book: re-reads are separate rows. Reads on different sites finishing within 7 days of each other are one read. A read some site counts but cannot date has no dates. The edition is the one at least two sites agree on, otherwise the first site in OOK_SOURCE_PRIORITY that names one.';
COMMENT ON COLUMN reads.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN reads.read_number IS 'Which read this is: 1 for the first. Dated reads first, in order, then undated ones, then one in progress.';
COMMENT ON COLUMN reads.status IS 'read (finished), dnf (stopped), reading or paused (in progress).';
COMMENT ON COLUMN reads.started IS 'When you started, if any site recorded it. Goodreads exports never do.';
COMMENT ON COLUMN reads.finished IS 'When you finished or stopped. NULL for a read in progress or one no site dated.';
COMMENT ON COLUMN reads.hardcover_edition_id IS 'The edition read, when known. Joins to editions.';
COMMENT ON COLUMN reads.sources IS 'The sites that recorded this read.';
COMMENT ON COLUMN reads.edition_named_by IS 'The sites that named the chosen edition, or [correction] when you corrected it.';

COMMENT ON TABLE editions IS 'The editions you read or own, with Hardcover''s metadata. Editions the sites attach to books you have not read are left out: a to-read book has no edition.';
COMMENT ON COLUMN editions.hardcover_edition_id IS 'Hardcover edition id. Joins to reads.';
COMMENT ON COLUMN editions.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN editions.title IS 'Title of this edition.';
COMMENT ON COLUMN editions.isbn13 IS 'ISBN-13.';
COMMENT ON COLUMN editions.isbn10 IS 'ISBN-10.';
COMMENT ON COLUMN editions.asin IS 'Amazon ASIN.';
COMMENT ON COLUMN editions.edition_format IS 'Format as the publisher describes it, e.g. Mass Market Paperback, Kindle.';
COMMENT ON COLUMN editions.reading_format IS 'How it is read: Read (print), Ebook or Listened (audio).';
COMMENT ON COLUMN editions.pages IS 'Page count of this edition.';
COMMENT ON COLUMN editions.audio_seconds IS 'Length of an audiobook, in seconds.';
COMMENT ON COLUMN editions.release_date IS 'Release date of this edition.';
COMMENT ON COLUMN editions.publisher IS 'Publisher.';
COMMENT ON COLUMN editions.language IS 'Language, e.g. English.';
COMMENT ON COLUMN editions.country IS 'Country of publication.';
COMMENT ON COLUMN editions.cover_url IS 'This edition''s cover image URL.';
COMMENT ON COLUMN editions.times_read IS 'Reads of this edition.';
COMMENT ON COLUMN editions.owned IS 'Whether a site marks this edition as owned.';
COMMENT ON COLUMN editions.sources IS 'The sites that name this edition for a read or a copy you own.';

COMMENT ON TABLE book_contributors IS 'Everyone credited on each book, with their role: Author, Translator, Illustrator, Narrator, Penciller and so on. From Hardcover when enriched, otherwise the authors the sites list.';
COMMENT ON COLUMN book_contributors.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN book_contributors.position IS 'Order of the credit, from 1.';
COMMENT ON COLUMN book_contributors.name IS 'The person''s name.';
COMMENT ON COLUMN book_contributors.role IS 'Their role, e.g. Author, Translator, Narrator, Penciller.';
COMMENT ON COLUMN book_contributors.hardcover_author_id IS 'Hardcover''s id for the person, to tell apart two people with one name.';

COMMENT ON TABLE book_series IS 'Every series each book belongs to, with its position. A book can be in several, e.g. Discworld and Discworld - Death.';
COMMENT ON COLUMN book_series.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN book_series.series IS 'Series name.';
COMMENT ON COLUMN book_series.position IS 'Position in the series; NULL if unnumbered.';
COMMENT ON COLUMN book_series.hardcover_series_id IS 'Hardcover''s id for the series.';

COMMENT ON TABLE staging_hardcover_reads IS 'Every read your Hardcover library records, from sync: one row per read, re-reads separate, each with the edition read. Empty until you sync; emptied when a Hardcover export is imported.';
COMMENT ON COLUMN staging_hardcover_reads.read_id IS 'Hardcover''s id for the read.';
COMMENT ON COLUMN staging_hardcover_reads.hardcover_book_id IS 'The book read. Joins to staging_hardcover.hardcover_book_id.';
COMMENT ON COLUMN staging_hardcover_reads.hardcover_edition_id IS 'The edition read, which can differ from the edition the book is shelved as.';
COMMENT ON COLUMN staging_hardcover_reads.started IS 'When you started.';
COMMENT ON COLUMN staging_hardcover_reads.finished IS 'When you finished or stopped; NULL for a read in progress.';
COMMENT ON COLUMN staging_hardcover_reads.paused IS 'When you paused it, if you did.';
COMMENT ON COLUMN staging_hardcover_reads.progress IS 'How far through you are, as a percentage.';
COMMENT ON COLUMN staging_hardcover_reads.progress_pages IS 'How far through you are, in pages.';

COMMENT ON TABLE corrections IS 'Your own fixes to what the sites say, applied by the merge on top of its rules and kept across re-imports and syncs: a book''s status or rating, or the edition of a read.';
COMMENT ON COLUMN corrections.correction_key IS 'book_id, field and read together, one correction each.';
COMMENT ON COLUMN corrections.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN corrections.field IS 'What is corrected: status, rating or edition.';
COMMENT ON COLUMN corrections.read_finished IS 'For an edition: the finish date of the read it applies to; NULL for every read of the book.';
COMMENT ON COLUMN corrections.value IS 'The corrected value: a status, a rating out of 5 (NULL for unrated), or a Hardcover edition id.';
COMMENT ON COLUMN corrections.note IS 'Why, if you said.';
COMMENT ON COLUMN corrections.created_at IS 'When the correction was made.';

COMMENT ON TABLE book_shelves IS 'Your shelves: Goodreads shelves, StoryGraph tags and Hardcover lists combined, one row per book per shelf. A shelf on several sites is one row. Goodreads'' read, to-read and currently-reading shelves are statuses, so they are in books.status instead.';
COMMENT ON COLUMN book_shelves.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN book_shelves.shelf IS 'The shelf''s name, e.g. Discworld, Murder Mysteries.';
COMMENT ON COLUMN book_shelves.shelf_key IS 'The name as letters and digits only, lower-cased: how the same shelf is recognised across sites.';
COMMENT ON COLUMN book_shelves.sources IS 'The sites that have the book on this shelf.';

COMMENT ON TABLE my_impressions IS 'What you recorded about a book yourself, as opposed to the community''s genres and moods in books: the moods, pace and character questions from your StoryGraph reviews, and moods and content warnings you tagged on StoryGraph or Hardcover. One row per book you recorded something for.';
COMMENT ON COLUMN my_impressions.book_id IS 'The book. Joins to books.book_id.';
COMMENT ON COLUMN my_impressions.moods IS 'Moods you gave it, lower-cased, e.g. funny, adventurous.';
COMMENT ON COLUMN my_impressions.pace IS 'Pace you gave it on StoryGraph: slow, medium or fast.';
COMMENT ON COLUMN my_impressions.plot_or_character_driven IS 'Plot, Character or A mix, from StoryGraph.';
COMMENT ON COLUMN my_impressions.strong_character_development IS 'Your answer on StoryGraph, e.g. Yes, It''s complicated.';
COMMENT ON COLUMN my_impressions.loveable_characters IS 'Your answer on StoryGraph.';
COMMENT ON COLUMN my_impressions.diverse_characters IS 'Your answer on StoryGraph.';
COMMENT ON COLUMN my_impressions.flawed_characters IS 'Your answer on StoryGraph.';
COMMENT ON COLUMN my_impressions.content_warnings IS 'Content warnings you recorded.';
COMMENT ON COLUMN my_impressions.sources IS 'The sites these came from.';
