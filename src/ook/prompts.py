"""Prompts the MCP server offers: whole questions, not single tool calls.

A tool is a verb; a prompt is a conversation worth having. These are the ones
that take several steps and a particular order -- a year in review reads the
reads, the ratings, the genres and the people behind them -- so a client can
offer them by name instead of the person describing the whole thing again.

Each function returns the text of a user message. They name the tables and
tools to reach for, and they say to ask the database for answers rather than
rows: a model that fetches a hundred books to count them spends tens of
thousands of tokens on arithmetic.

They are text, never SQL: a prompt cannot read the library itself, and nothing
here runs against the database.
"""

from __future__ import annotations

from collections.abc import Callable

#: How every prompt ends. Repeated advice, kept in one place.
_HOUSE_STYLE = (
    "Use describe_schema before writing SQL, and check a value's exact "
    "spelling there before filtering on it. Ask query for answers -- counts, "
    "averages, top tens -- rather than fetching rows to work them out. Say "
    "when a figure rests on a handful of books, and when something is missing "
    "rather than zero: NULL means unknown."
)


def year_in_review(year: str) -> str:
    """Look back over a year of reading, the way a wrapped-up summary would."""
    return (
        f"Write me a year in review for {year}, from my reading library.\n\n"
        f"Work from reads finished in {year} (reads.finished), joined to books. "
        f"Start with the shape of it, from stats by month for {year} and by "
        f"year for the years before: how many books and pages, month by "
        f"month, how many I gave up on, and how my ratings ran.\n\n"
        f"Then go beyond the counts:\n"
        f"- the books of the year for me, and the ones I regretted\n"
        f"- what changed from the year before: more or fewer books, different "
        f"genres or moods, longer or shorter books, a harsher or kinder average\n"
        f"- authors I read most, and any new to me that year\n"
        f"- series I started, continued or finished\n"
        f"- re-reads, and what they say\n"
        f"- where my rating and the Hardcover community's (community_rating) "
        f"disagree most\n\n"
        f"Write it as a few paragraphs I would enjoy reading, with the numbers "
        f"in them rather than in a table. At the end, offer to write the "
        f"year_in_review page too: covers and charts, as a file to keep. "
        f"{_HOUSE_STYLE}"
    )


def what_should_i_read_next(mood: str = "anything", length: str = "") -> str:
    """Pick the next book from my to-read list, for a mood and a length."""
    how_long = f" I would like something {length}." if length.strip() else ""
    return (
        f"Help me choose what to read next from my to-read list (books with "
        f"status 'want'). I am in the mood for: {mood}.{how_long}\n\n"
        f"Work from my own to-read list, not from books in general. Start from "
        f"pick, with the mood and length as filters where they fit its moods "
        f"and lengths, and ask it for more than three. Weigh what "
        f"I already rate highly -- authors, genres, moods, series, length -- "
        f"against what the mood asks for. Prefer the next unread book of a "
        f"series I am partway through (pick and series say which) over "
        f"starting a new one, unless the mood says otherwise, and say how "
        f"long each candidate has sat on the list (date_added).\n\n"
        f"Give me three candidates, best first. For each: the book, why it fits "
        f"what I asked for, and what in my own reading makes you think I will "
        f"like it. Then say which one you would pick up, and why.\n\n"
        f"{_HOUSE_STYLE}"
    )


def taste_profile() -> str:
    """Describe what my ratings say about me, and where they mislead."""
    return (
        "Tell me what my reading says about my taste.\n\n"
        "Start from taste, which scores authors, genres and moods against my "
        "usual with small samples discounted; query for the rest. "
        "Cover what I rate highly and what I do not -- authors, genres, moods, "
        "series, length, publication decades -- what I abandon (status 'dnf') "
        "and what I re-read, and where I differ from Hardcover readers "
        "(community_rating), both the books I love that others do not and the "
        "reverse.\n\n"
        "Then the harder part: what would surprise me? A pattern I probably "
        "have not noticed, something my ratings say that my to-read list does "
        "not, or a blind spot worth filling. Be specific and name books.\n\n"
        "Be honest about how solid each claim is: an average over three books "
        "is a hint, not a fact. " + _HOUSE_STYLE
    )


def author_deep_dive(name: str) -> str:
    """Everything my library holds about one author, translator or illustrator."""
    return (
        f"Tell me about {name} in my library.\n\n"
        f"Find them in book_contributors, by hardcover_author_id where there "
        f"is one rather than by name, since two people can share a name; say "
        f"so if more than one person matches, and check near spellings with "
        f"describe_schema's search.\n\n"
        f"Cover: which of their books I have read and when, how I rated them "
        f"against my own average and against Hardcover readers', the roles "
        f"they held (author, translator, illustrator...), the series of theirs "
        f"I am in and how far along, who they keep working with among the "
        f"people in my library, and what of theirs is on my to-read list.\n\n"
        f"{_HOUSE_STYLE}"
    )


def catch_up() -> str:
    """Bring in what changed on Hardcover, and say what it means."""
    return (
        "Catch my library up with Hardcover, then tell me what changed.\n\n"
        "Run sync first. Then, for whatever it brought in: what I finished or "
        "gave up on, how I rated it against my usual, whether it fits what I "
        "have been reading lately or is a departure, and anything it moves "
        "along -- a series I am partway through, an author I keep coming back "
        "to, a book that sat on my to-read list a long time.\n\n"
        "If sync found nothing new, say so plainly and tell me what I last "
        "finished instead. If my to-read lists have drifted apart between "
        "the sites, offer to run to_read_export, which writes files each "
        "site can import. " + _HOUSE_STYLE
    )


#: Every prompt the server offers, in the order a client should show them.
PROMPTS: tuple[Callable[..., str], ...] = (
    year_in_review,
    what_should_i_read_next,
    taste_profile,
    author_deep_dive,
    catch_up,
)
