"""ook: query and explore your reading from Goodreads, StoryGraph and Hardcover."""

from importlib.metadata import PackageNotFoundError, version

try:
    #: The installed package's version, so pyproject.toml is the one place it
    #: is written down.
    __version__ = version("ook")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0+unknown"
