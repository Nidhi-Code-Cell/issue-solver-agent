"""Who may sign in: an optional list of GitHub accounts.

An entry is a login (``octocat``) or a numeric id written ``id:583231``. A login can be given up
by its owner and claimed by somebody else, so the id is the stronger choice; the login is easier
to read. Logins are compared without regard to case, because GitHub treats them that way.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

# GitHub logins: letters, digits and single hyphens, not starting or ending with one, 39 at most.
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
_ID = re.compile(r"id:([0-9]{1,18})")


@dataclass(frozen=True)
class Allowlist:
    """The accounts allowed to sign in. Empty means anyone with a GitHub account may."""

    logins: frozenset[str] = frozenset()
    ids: frozenset[int] = frozenset()

    @property
    def is_open(self) -> bool:
        return not self.logins and not self.ids

    def allows(self, login: str, github_id: int) -> bool:
        """True if this account may use the server. An open list allows everyone."""
        if self.is_open:
            return True
        return github_id in self.ids or login.lower() in self.logins


@lru_cache(maxsize=16)
def parse_allowlist(value: str) -> Allowlist:
    """Read the setting. Raises ``ValueError`` naming the first entry that is not understood.

    Cached: the setting does not change while the server runs, and this is asked on every request.
    """
    logins: set[str] = set()
    ids: set[int] = set()
    for raw in value.split(","):
        entry = raw.strip()
        if not entry:
            continue
        as_id = _ID.fullmatch(entry)
        if as_id:
            ids.add(int(as_id.group(1)))
        elif _LOGIN.fullmatch(entry):
            logins.add(entry.lower())
        else:
            raise ValueError(f"{entry!r} is neither a GitHub login (octocat) nor an id (id:583231)")
    return Allowlist(frozenset(logins), frozenset(ids))
