"""Ghost-citation checks: find each reference and confirm that it exists, with these authors and this year.

This is the only part of blindlint that uses the network, and only when asked (`--online`).
"""

from .refs import Reference, references_for
from .sources import Settings
from .verify import Result, check_references, lookup, run_lookup

__all__ = ["Reference", "Result", "Settings", "check_references", "lookup", "references_for", "run_lookup"]
