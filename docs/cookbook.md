# Query cookbook

Recipes for `ook query`, DuckDB's web UI (`ook ui`), or an assistant through
the `query` tool. Every query on this page is run by the test suite against a
small library built the way yours is -- imported, matched, enriched and
merged -- so none of them can rot quietly.

Run one from the terminal:

```bash
ook query "SELECT genre, count(*) AS books FROM (SELECT unnest(genres) AS genre FROM books WHERE status = 'read') GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
```

Two habits worth keeping. **Ask for the answer, not the rows:** a count or an
average is a few lines, where `SELECT *` is a wall, and results are capped at
100 rows. **Check spellings before filtering:** `ook describe-schema --table
books --column genres` shows what a column actually holds, and a wrong
spelling matches nothing rather than failing.

Statuses are always one of `read`, `reading`, `paused`, `want` and `dnf`.
Every table joins on `book_id`; [the data model](data-model.md) says what each
holds.

## Your reading

### Books read each year

A re-read counts again in `reads`, once in `books`.

```sql
SELECT year(finished)          AS year,
       count(*)                AS reads,
       count(DISTINCT book_id) AS books
FROM reads
WHERE status = 'read' AND finished IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

### Pages read each year

A read's length is its edition's, or the book's when the edition is not
known. `ook stats` does the same, with more.

```sql
SELECT year(r.finished)                     AS year,
       sum(coalesce(e.pages, b.pages))      AS pages,
       count(*) FILTER (coalesce(e.pages, b.pages) IS NULL) AS reads_without_pages
FROM reads r
JOIN books b USING (book_id)
LEFT JOIN editions e USING (hardcover_edition_id)
WHERE r.status = 'read' AND r.finished IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

### Which months you read in

```sql
SELECT monthname(finished) AS month, count(*) AS reads
FROM reads
WHERE status = 'read' AND finished IS NOT NULL
GROUP BY month(finished), monthname(finished)
ORDER BY month(finished);
```

### Books you have read more than once

```sql
SELECT b.title, count(*) AS reads
FROM reads r
JOIN books b USING (book_id)
WHERE r.status = 'read'
GROUP BY b.title
HAVING count(*) > 1
ORDER BY reads DESC, b.title;
```

### Books you gave up on

```sql
SELECT b.title, b.authors[1] AS author, r.finished AS gave_up
FROM reads r
JOIN books b USING (book_id)
WHERE r.status = 'dnf'
ORDER BY r.finished DESC NULLS LAST;
```

### How long a book takes you

Only reads with a start date, which mostly means StoryGraph and Hardcover
ones. Both days count, so a book started and finished on one day took one.

```sql
SELECT b.title, r.started, r.finished,
       date_diff('day', r.started, r.finished) + 1 AS days
FROM reads r
JOIN books b USING (book_id)
WHERE r.status = 'read' AND r.started IS NOT NULL AND r.finished IS NOT NULL
ORDER BY days;
```

### Your most-read authors

`book_contributors` holds everyone credited, with their role: translators and
illustrators too, so ask for authors.

```sql
SELECT c.name,
       count(DISTINCT c.book_id)  AS books,
       round(avg(b.my_rating), 2) AS average_rating
FROM book_contributors c
JOIN books b USING (book_id)
WHERE c.role = 'Author' AND b.status = 'read'
GROUP BY c.name
ORDER BY books DESC, average_rating DESC NULLS LAST
LIMIT 10;
```

### Your most-read genres

Genres are Hardcover readers' tags, and a book has several, so the counts add
up to more than your book count. `ook taste` says which you rate highest.

```sql
SELECT genre, count(*) AS books
FROM (SELECT unnest(genres) AS genre FROM books WHERE status = 'read')
GROUP BY 1
ORDER BY books DESC, genre
LIMIT 10;
```

## Ratings

### You against Hardcover's readers

```sql
SELECT title,
       my_rating,
       round(community_rating, 2)             AS readers,
       round(my_rating - community_rating, 2) AS difference
FROM books
WHERE my_rating IS NOT NULL AND community_rating IS NOT NULL
ORDER BY abs(my_rating - community_rating) DESC
LIMIT 10;
```

### How your ratings are spread

```sql
SELECT my_rating, count(*) AS books
FROM books
WHERE status = 'read' AND my_rating IS NOT NULL
GROUP BY 1
ORDER BY 1 DESC;
```

### Books the sites rate differently

`my_rating` is the first site in `OOK_RATING_PRIORITY` with a rating; every
site's is kept beside it. Goodreads has whole stars only, so a 5 beside a
4.75 is rounding.

```sql
SELECT title, goodreads_rating, storygraph_rating, hardcover_rating,
       my_rating, my_rating_source
FROM books
WHERE len(list_distinct(list_filter(
          [goodreads_rating, storygraph_rating, hardcover_rating],
          lambda r: r IS NOT NULL))) > 1
ORDER BY title;
```

### Ratings by decade published

```sql
SELECT (release_year // 10) * 10  AS decade,
       count(*)                   AS books,
       round(avg(my_rating), 2)   AS average_rating
FROM books
WHERE status = 'read' AND my_rating IS NOT NULL AND release_year IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

## The to-read list

### What has waited longest

`ook pick` ranks the list properly; this is just the queue.

```sql
SELECT title, authors[1] AS author, date_added,
       date_diff('day', date_added, current_date) AS days_waiting
FROM books
WHERE status = 'want' AND date_added IS NOT NULL
ORDER BY date_added
LIMIT 10;
```

### Unread books by authors you rate highly

```sql
WITH loved AS (
    SELECT c.name
    FROM book_contributors c
    JOIN books b USING (book_id)
    WHERE c.role = 'Author' AND b.status = 'read'
    GROUP BY c.name
    HAVING avg(b.my_rating) >= 4.5
)
SELECT b.title, c.name AS author
FROM books b
JOIN book_contributors c USING (book_id)
WHERE b.status = 'want' AND c.role = 'Author' AND c.name IN (SELECT name FROM loved)
ORDER BY author, b.title;
```

### Books on only one site

`sources` lists the sites that have a book. `ook to-read-export` writes files
to bring the to-read lists into line.

```sql
SELECT sources[1] AS only_on, status, count(*) AS books
FROM books
WHERE len(sources) = 1
GROUP BY ALL
ORDER BY only_on, status;
```

## Series and shelves

### Series you have started

`book_series` holds only your own books, so this cannot see what you are
missing; `ook series` knows each series in full.

```sql
SELECT s.series,
       count(*) FILTER (b.status = 'read')          AS read,
       count(*) FILTER (b.status = 'want')          AS to_read,
       max(s.position) FILTER (b.status = 'read')   AS furthest
FROM book_series s
JOIN books b USING (book_id)
GROUP BY s.series
HAVING count(*) FILTER (b.status = 'read') > 0
ORDER BY s.series;
```

### Books on each shelf

Goodreads shelves, StoryGraph tags and Hardcover lists, as one.

```sql
SELECT shelf, count(*) AS books, list_distinct(flatten(list(sources))) AS sites
FROM book_shelves
GROUP BY shelf
ORDER BY books DESC, shelf;
```

### The moods you tagged yourself

From your StoryGraph reviews, apart from Hardcover readers' moods in `books`.

```sql
SELECT mood, count(*) AS books
FROM (SELECT unnest(moods) AS mood FROM my_impressions)
GROUP BY 1
ORDER BY books DESC, mood;
```

## Editions

### What you read on

```sql
SELECT coalesce(e.edition_format, 'unknown') AS format, count(*) AS reads
FROM reads r
LEFT JOIN editions e USING (hardcover_edition_id)
WHERE r.status = 'read'
GROUP BY 1
ORDER BY reads DESC, format;
```

### The editions you read most

```sql
SELECT e.title, e.edition_format, e.publisher, e.times_read
FROM editions e
ORDER BY e.times_read DESC, e.title
LIMIT 10;
```

## Checking the data

### Books missing a cover or description

```sql
SELECT title,
       cover_url IS NULL   AS no_cover,
       description IS NULL AS no_description
FROM books
WHERE cover_url IS NULL OR description IS NULL
ORDER BY title;
```

### How each site's rows were matched

`book_identity` says how each exported row was placed on a Hardcover book:
`pending` rows have not been looked up yet (`ook resolve`), `not_found` ones
were looked up and left alone rather than guessed.

```sql
SELECT source, method, count(*) AS rows
FROM book_identity
GROUP BY ALL
ORDER BY source, rows DESC;
```

### Where the sites disagree on status

`ook disagreements` says the same with each one's reason.

```sql
SELECT title, goodreads_status, storygraph_status, hardcover_status,
       status AS in_ook
FROM books
WHERE len(list_distinct(list_filter(
          [goodreads_status, storygraph_status, hardcover_status],
          lambda s: s IS NOT NULL))) > 1
ORDER BY title;
```

### Your corrections

```sql
SELECT b.title, c.field, c.value, c.read_finished, c.note
FROM corrections c
JOIN books b USING (book_id)
ORDER BY c.created_at;
```
