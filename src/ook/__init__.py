"""ook: query and explore your reading from Goodreads, StoryGraph and Hardcover."""

from importlib.metadata import PackageNotFoundError, version

try:
    #: The installed package's version, so pyproject.toml is the one place it
    #: is written down. The distribution is "project-ook" (plain "ook" was
    #: taken on PyPI); the module and the commands are still ook.
    __version__ = version("project-ook")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0+unknown"
