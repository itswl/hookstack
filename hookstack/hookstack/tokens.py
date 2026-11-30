"""An agent's token: minted once, shown once, stored as a digest.

`hka_` and 48 hex characters — 192 bits, which is beyond anything worth
guessing and short enough to paste. The prefix is load-bearing in a log: a
value that starts `hka_` is an agent's key to THIS door and to nothing else,
and a person reading a leaked line knows at once what it opens and where to
revoke it. The plain text exists exactly once, in the answer to the call that
made it; the ledger keeps the sha256, so a copy of the ledger mints nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

PREFIX = "hka_"
_SHAPE = re.compile(r"hka_[0-9a-f]{48}")


def mint() -> str:
    """A new token. Call it once per agent; the value is never kept."""
    return PREFIX + secrets.token_hex(24)


def well_formed(token: str | None) -> bool:
    """Whether this could be an agent's token at all, before any lookup."""
    return _SHAPE.fullmatch(str(token or "")) is not None


def digest(token: str) -> str:
    """What the ledger stores in place of the token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def same(left: str, right: str) -> bool:
    """Equal, without saying how far they agree. For the two person keys."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
