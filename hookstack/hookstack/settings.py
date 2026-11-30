"""Process configuration from environment variables.

Everything here is OPERATIONAL — tokens, addresses, limits — and differs per
deployment. What an agent may do is not here: that is the leash, a person's,
kept in the door's own ledger and changed through `hookstack agent …`, never
through an environment variable a container could be handed.

THE THREE SERVICES' TOKENS live here because the door federates: it holds what
the pipe, the judge and each node would otherwise have asked the caller for, so
an agent holds ONE token, for ONE door, and that token is revocable from one
place. That is the trade this component exists to make — a service's token is
all-or-nothing, and an agent's is a grant at a rung.

Every variable is read here and nowhere else, in one `load()`, with its comment
above the field: `scripts/gen_reference.py` builds the reference table from
exactly this shape, so a knob cannot go undocumented.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _nodes(raw: str) -> dict[str, str]:
    """`name=url` pairs from HOOKSTACK_NODES, in the order written. A pair that
    is missing either half is dropped: a typo in a list must not stop the door."""
    out: dict[str, str] = {}
    for part in raw.split(","):
        name, _, url = part.partition("=")
        if name.strip() and url.strip():
            out[name.strip()] = url.strip().rstrip("/")
    return out


def _node_tokens(names: list[str], shared: str) -> dict[str, str]:
    """Each node's console token: its own variable, else the one shared by all."""
    return {
        name: os.environ.get(f"HOOKSTACK_NODE_TOKEN_{name.upper().replace('-', '_')}", "").strip() or shared
        for name in names
    }


@dataclass(frozen=True, slots=True)
class Settings:
    # Address the server binds to.
    host: str = "127.0.0.1"
    # Port the server listens on.
    port: int = 8400
    # The door's own ledger: agents, their grants, every act, every hand-over.
    db_path: str = "hookstack.db"
    # A person's key for READS. Empty leaves the reads open to whoever reaches
    # the port — the same single-operator mode the pipe and the judge have.
    read_token: str = ""
    # A person's key for the LEASH (make, revoke, grant) and for acting through
    # the write operations as a person. Empty disables both: an unconfigured
    # door has no admin surface at all, and only agents with tokens can write.
    admin_token: str = ""
    # The pipe's address, inside the network the two share.
    relay_url: str = "http://127.0.0.1:8100"
    # The pipe's read key, for its two feeds.
    # It is the pipe's own HOOKRELAY_READ_TOKEN; empty where the pipe's feeds are open.
    relay_read_token: str = ""
    # The pipe's admin key: its silences, its retries and the door every press is written down at.
    relay_admin_token: str = ""
    # The judge's address; set and empty where a deployment has no judge.
    # None is read then, and its two operations say so.
    judge_url: str = "http://127.0.0.1:8200"
    # The judge's one token, for its reads.
    # When it is set on the judge, it opens the judge's label and ruling doors too.
    judge_read_token: str = ""
    # Investigator nodes by name, as `name=http://host:port` pairs.
    # A node the door is not told about is a node no agent can reach, which is the boundary.
    nodes: dict[str, str] = field(default_factory=dict)
    # Each node's console token, from HOOKSTACK_NODE_TOKEN_<NAME>.
    # The name is uppercased, dashes as underscores; HOOKSTACK_NODE_TOKEN is the one shared by all.
    node_tokens: dict[str, str] = field(default_factory=dict)
    # The pipe's front door for what an agent hands to people.
    # An `operator` source in the pipe's config; empty, an agent cannot hand anything over.
    signal_url: str = ""
    # The secret that source verifies with.
    # The pipe's own convention: empty means the door takes the signal unsigned, on a private network only.
    signal_secret: str = ""
    # The pipe's board as the person's browser reaches it. Set, every card an
    # agent hands over carries a link to it; empty, the card says "the board"
    # and nothing more.
    board_url: str = ""
    # How long a taken item stays one agent's before another may take it.
    taken_for_minutes: int = 30
    # The most write operations one agent may attempt in a minute. A loop that
    # presses a hundred times is stopped here, before it reaches a service.
    action_rate_per_minute: int = 60
    # How long the door's own record is kept; 0 keeps it forever.
    retention_days: int = 90  # 0 = keep forever
    # How many unruled reports `list_work` names. Hundreds are unruled on an
    # unattended deployment and they do not block anything: named up to this
    # many, and the rest is a count.
    unruled_cap: int = 5
    # The longest a `list_work` call may hold on an empty queue when asked to wait.
    max_wait_seconds: int = 60
    # How often a waiting `list_work` call looks again; never below half a second.
    poll_seconds: float = 2.0
    # One call to a service, before the door gives up and says so.
    timeout_seconds: float = 8.0

    @classmethod
    def load(cls) -> Settings:
        nodes = _nodes(os.environ.get("HOOKSTACK_NODES", ""))
        return cls(
            host=os.environ.get("HOOKSTACK_HOST", "127.0.0.1"),
            port=_int("HOOKSTACK_PORT", 8400),
            db_path=os.environ.get("HOOKSTACK_DB", "hookstack.db"),
            read_token=os.environ.get("HOOKSTACK_READ_TOKEN", ""),
            admin_token=os.environ.get("HOOKSTACK_ADMIN_TOKEN", ""),
            relay_url=os.environ.get("HOOKSTACK_RELAY_URL", "http://127.0.0.1:8100").rstrip("/"),
            relay_read_token=os.environ.get("HOOKSTACK_RELAY_READ_TOKEN", ""),
            relay_admin_token=os.environ.get("HOOKSTACK_RELAY_ADMIN_TOKEN", ""),
            judge_url=os.environ.get("HOOKSTACK_JUDGE_URL", "http://127.0.0.1:8200").rstrip("/"),
            judge_read_token=os.environ.get("HOOKSTACK_JUDGE_READ_TOKEN", ""),
            nodes=nodes,
            node_tokens=_node_tokens(list(nodes), os.environ.get("HOOKSTACK_NODE_TOKEN", "").strip()),
            signal_url=os.environ.get("HOOKSTACK_SIGNAL_URL", "").rstrip("/"),
            signal_secret=os.environ.get("HOOKSTACK_SIGNAL_SECRET", ""),
            board_url=os.environ.get("HOOKSTACK_BOARD_URL", "").strip().rstrip("/"),
            taken_for_minutes=_int("HOOKSTACK_TAKEN_FOR_MINUTES", 30),
            action_rate_per_minute=_int("HOOKSTACK_ACTION_RATE_PER_MINUTE", 60),
            retention_days=_int("HOOKSTACK_RETENTION_DAYS", 90),
            unruled_cap=_int("HOOKSTACK_UNRULED_CAP", 5),
            max_wait_seconds=_int("HOOKSTACK_MAX_WAIT_SECONDS", 60),
            poll_seconds=max(0.5, _float("HOOKSTACK_POLL_SECONDS", 2.0)),
            timeout_seconds=_float("HOOKSTACK_TIMEOUT_SECONDS", 8.0),
        )
