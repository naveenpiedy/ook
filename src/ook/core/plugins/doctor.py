"""The doctor command: is ook set up, and what is left to do?

The checks live in :mod:`ook.core.doctor`.
"""

from __future__ import annotations

from ook.core import doctor as doctor_core
from ook.core.doctor import Diagnosis
from ook.core.registry import plugin


@plugin(category="setup", open_world=True)
def doctor(online: bool = False) -> Diagnosis:
    """Check that ook is set up, and say what to do next.

    Versions, settings and the .env read, the library -- whether it is
    there, opens and is current, and what is left to import, look up or
    enrich -- the output folder, the Hardcover token, the MCP server's
    dependencies, and plugins. Changes nothing, creates nothing, and never
    shows the token. Run it first when something is not working, and
    include it in a bug report.

    Args:
        online: Also ask Hardcover whether it accepts the token, and whose
            it is: one request. Otherwise nothing leaves the machine.

    Returns:
        Each check with its status -- ok, warn, fail or info -- and what to
        do about it; a failure means something stops ook working.
    """
    return doctor_core.diagnose(online)
