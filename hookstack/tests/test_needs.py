"""The rules behind "what needs a person", in the package two readers share.

`scripts/needs_you.py` prints the morning card from them on a clock, and the
door lists each waiting card as work an agent may answer or hand over. The
card's own suite (`hookrelay/tests/test_needs_you.py`) holds the rules through
the script; this holds the branches the card's fixtures never reach — a fix
that did not hold, an ending outside the window, a chain the pipe dropped —
and the card's own edges, because both readers print the same lines.
"""

from __future__ import annotations

from typing import Any

from hookstack import needs

NOW = 1_800_000_000.0


def _hop(id_: int, at: float, door: str, title: str = "disk 94%", **extra: Any) -> dict[str, Any]:
    return {"id": id_, "at": at, "door": door, "title": title, "outcome": "routed", "to": ["x"], **extra}


def _row(id_: int, source: str, title: str = "disk 94%", **extra: Any) -> dict[str, Any]:
    return {"id": id_, "source": source, "title": title, "received_at": 0, "fields": {}, "deliveries": [], **extra}


def _figures(chains: list[dict[str, Any]], rows: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return needs.analyse({"chains": chains}, {"queue": kw.pop("queue", {}), "recent": rows}, now=NOW, **kw)


def test_the_kinds_the_pipe_writes_and_the_way_its_counts_are_read() -> None:
    assert needs._kind({"source": "absence"}) == "absence"
    assert needs._kind({"source": "watch", "fields": {"door": "round-3"}}) == "absence"
    assert needs._kind({"source": "judge-notify"}) == "verdict"
    assert needs._kind({"source": "probe-notify"}) == "probe"
    assert needs._kind({"source": "watch-due"}) == "tick"
    assert needs._kind({"source": "inbound"}) == "alert"
    assert needs._kind({"source": "card-action", "fields": {"kind": "approve"}}) == "approve"
    assert needs._kind({}) == "alert"

    assert needs._count("2") == 2.0 and needs._count(None) == 0.0 and needs._count("many") == 0.0
    assert needs._work_outcome({"probe_status": "failed", "changed_files": "9"}) == "work_failed", (
        "a failed run changed nothing"
    )
    assert needs._work_outcome({"changed_files": "1"}) == "carried_out"
    assert needs._work_outcome({"blocked": "1"}) == "work_blocked"
    assert needs._work_outcome({}) == "work_reported"
    assert needs._work_outcome({"changed_files": "two", "blocked": "three"}) == "work_reported", (
        "a count that is not one is none"
    )


def test_chains_that_count_nowhere_or_only_as_ended() -> None:
    chains = [
        {"chain": "a", "started_at": NOW, "hops": []},  # nothing joined yet
        {"chain": "b", "hops": [_hop(2, NOW - 9000, "inbound", outcome="dropped")]},  # never routed
        {"chain": "c", "hops": [_hop(3, NOW - 100, "watch-due", "round")]},  # a tick on its own
        {  # a fix that did not hold: the board's red, never a "waiting" line
            "chain": "d",
            "hops": [
                _hop(4, NOW - 9000, "inbound", "mem"),
                _hop(5, NOW - 8900, "probe-notify", "mem · fix did not hold", session="probe:inbound:4"),
            ],
        },
        {  # held an hour ago: ended well
            "chain": "e",
            "hops": [_hop(6, NOW - 3700, "inbound", "io"), _hop(7, NOW - 3600, "probe-notify", "io · fix held")],
        },
        {  # held forty hours ago, outside the day the card sums
            "chain": "f",
            "hops": [
                _hop(8, NOW - 40 * 3600, "inbound", "old"),
                _hop(9, NOW - 40 * 3600 + 60, "probe-notify", "old · fix held"),
            ],
        },
        {"chain": "g", "hops": [_hop(10, NOW - 5000, "inbound", "net")]},  # recovered below
        {  # a plan whose work carried it out two days ago
            "chain": "h",
            "hops": [
                _hop(12, NOW - 50 * 3600, "watch", "log cleanup"),
                _hop(13, NOW - 50 * 3600 + 10, "plan-approved", "plan handed off", session="a", by_work=True),
                _hop(14, NOW - 49 * 3600, "work-notify", "plan handed off · investigation", session="b"),
            ],
        },
        {  # a plan whose work reported and named nothing: neither ended nor waiting
            "chain": "i",
            "hops": [
                _hop(15, NOW - 3000, "watch", "log cleanup 2"),
                _hop(16, NOW - 2990, "plan-approved", "plan handed off", session="a", by_work=True),
                _hop(17, NOW - 2900, "work-notify", "plan handed off · investigation", session="b"),
            ],
        },
    ]
    rows = [
        _row(2, "inbound"),
        _row(3, "watch-due", "round"),
        _row(4, "inbound", "mem"),
        _row(6, "inbound", "io"),
        _row(8, "inbound", "old"),
        _row(10, "inbound", "net", received_at=NOW - 5000),
        _row(11, "inbound", "net", received_at=NOW - 4000, is_recovery=1),
        _row(14, "work-notify", fields={"probe_status": "completed", "changed_files": "2"}),
        _row(17, "work-notify", fields={"probe_status": "completed", "changed_files": "0"}),
        _row(18, "inbound", "net", received_at=NOW - 6000, is_recovery=1),  # BEFORE the alert: not its recovery
    ]
    figures = _figures(chains, rows)
    assert figures["waiting"] == [], "nothing here asks for a person"
    assert figures["ended_well"] == 2, (
        "the fix held an hour ago and the recovery an hour ago; not the forty-hour-old one"
    )
    assert figures["quiet"] == 2, "the dropped alert and the tick; a chain with no hops is not yet a chain"
    assert figures["chains"] == 9
    # Forty hours is outside the day; a window of two days counts it.
    assert _figures(chains, rows, hours=48)["ended_well"] == 3


def test_a_recovery_is_the_earliest_one_within_a_day_of_the_alert() -> None:
    def chains_after(*recoveries: float) -> dict[str, Any]:
        rows = [_row(20, "inbound", "net", received_at=NOW - 9000), _row(21, "probe-notify", "net")]
        for ident, at in enumerate(recoveries, start=22):
            rows.append(_row(ident, "inbound", "net", received_at=at, is_recovery=1))
        # A recovery of ANOTHER alert, and a repeat that is not a recovery.
        rows.append(_row(40, "inbound", "other", received_at=NOW - 8000, is_recovery=1))
        rows.append(_row(41, "inbound", "net", received_at=NOW - 8500))
        return {
            "chain": "20",
            "hops": [
                _hop(20, NOW - 9000, "inbound", "net"),
                _hop(21, NOW - 8900, "probe-notify", "net · investigation", session="probe:inbound:20"),
            ],
        }, {"queue": {}, "recent": rows}  # type: ignore[return-value]

    timeline, status = chains_after()
    asked = needs.analyse({"chains": [timeline]}, status, now=NOW)
    # An investigation that asked nothing and is a day old counts nowhere until a recovery.
    assert (asked["waiting"], asked["ended_well"], asked["in_flight"]) == ([], 0, 0)

    timeline, status = chains_after(NOW - 8000, NOW - 7000)
    earliest = needs.analyse({"chains": [timeline]}, status, now=NOW)
    assert earliest["ended_well"] == 1, "recovered, so ended"

    # Only recoveries AFTER the alert and within a day of it are its own.
    timeline, status = chains_after(NOW - 90000)
    assert needs.analyse({"chains": [timeline]}, status, now=NOW)["ended_well"] == 0

    timeline, status = chains_after(NOW - 3000)
    assert needs.analyse({"chains": [timeline]}, status, now=NOW)["ended_well"] == 1


def test_an_approved_procedure_is_in_flight_until_something_reports_after_it() -> None:
    def chain(*after: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return {
            "chain": "50",
            "hops": [
                _hop(50, NOW - 9000, "inbound", "queue"),
                _hop(51, NOW - 8900, "probe-notify", "queue · investigation", session="probe:inbound:50"),
                _hop(52, NOW - 8000, "card-action", "card action: approve"),
                *after,
            ],
        }, [
            _row(50, "inbound", "queue"),
            _row(52, "card-action", "card action: approve", fields={"kind": "approve", "actor": "ou_x"}),
        ]

    def figures(*after: dict[str, Any]) -> dict[str, Any]:
        one, rows = chain(*after)
        return _figures([one], rows)

    assert figures()["in_flight"] == 1, "approved, nothing back: the machine's to finish"
    reported = figures(_hop(53, NOW - 7000, "probe-notify", "queue · investigation", session="probe:inbound:50"))
    assert (reported["in_flight"], reported["waiting"], reported["ended_well"]) == (
        0,
        [],
        0,
    ), "answered by the report"
    # A press after the approval is not the report the approval waits for.
    followed = figures(_hop(54, NOW - 7000, "card-action", "card action: follow-up"))
    assert (followed["in_flight"], followed["waiting"]) == (1, []), "still in flight, and asking nobody"

    # No approval at all: an investigation that asked nothing and is hours old.
    one, rows = chain()
    one["hops"] = one["hops"][:2]
    rows = rows[:1]
    assert _figures([one], rows)["in_flight"] == 0


def test_a_press_by_whomever_answers_the_card_and_who_is_read_elsewhere() -> None:
    """An agent's press ends the wait exactly as a person's does — the card is
    waiting on no one after either. Who answered is `/attention`'s to say."""
    hops = [
        _hop(60, NOW - 7200, "inbound"),
        _hop(61, NOW - 7100, "probe-notify", "disk 94% · investigation", asked=["Approve: df -h"]),
    ]
    rows = [_row(60, "inbound"), _row(61, "probe-notify", "disk 94% · investigation")]
    assert [w["chain"] for w in _figures([{"chain": "60", "hops": hops}], rows)["waiting"]] == ["60"]

    # As the pipe serves them: a timeline hop carries the union of what its cards
    # asked, and each delivery on /status carries what THAT card asked, per channel.
    hops[1]["asked"] = ["Approve: df -h", "Why?"]
    rows[1] = _row(61, "probe-notify", "disk 94% · investigation", deliveries=[{"channel": "ops", "asked": ["Why?"]}])
    with_delivery = _figures([{"chain": "60", "hops": hops}], rows)["waiting"][0]
    assert with_delivery["asked"] == ["Approve: df -h", "Why?"] and with_delivery["on"] == ["ops"]
    assert with_delivery["since"] == NOW - 7100 and with_delivery["title"] == "disk 94%"

    for actor in ("ou_person", "agent:night-shift"):
        pressed = [
            *hops,
            _hop(62, NOW - 7000, "card-action", "card action: approve"),
        ]
        pressed_rows = [
            *rows,
            _row(62, "card-action", "card action: approve", fields={"kind": "approve", "actor": actor}),
        ]
        after = _figures([{"chain": "60", "hops": pressed}], pressed_rows)
        assert after["waiting"] == [], actor


def test_the_card_leads_with_what_waits_and_keeps_to_its_size() -> None:
    waiting = [
        {"chain": str(i), "title": f"alert {i}", "asked": ["Approve: x"], "since": NOW - 3 * 86400, "on": []}
        for i in range(10)
    ]
    waiting[3] = {"chain": "b", "title": "stuck", "asked": [], "since": NOW - 90000, "on": [], "blocked": True}
    figures = {
        "waiting": waiting,
        "in_flight": 2,
        "dead": 1,
        "queued": 3,
        "ended_well": 4,
        "quiet": 5,
        "chains": 12,
        "hours": 24,
    }
    card = needs.signal(figures, now=NOW, board="http://127.0.0.1:8100/")
    assert card["title"].startswith("Needs you · 10 waiting · ")
    assert (card["level"], card["origin"], card["kind"]) == ("low", "needs-you", "report")
    lines = card["detail"].splitlines()
    assert lines[0] == "· alert 0 — asked 3d ago: Approve: x  (#0)"
    assert lines[1].startswith("· alert 1 — asked 3d ago")
    assert lines[3] == "· stuck — the work run changed nothing 1d ago and named what it is missing  (#b)"
    assert lines[8] == "· and 2 more"
    assert lines[9] == "in flight 2 · dead letters 1 (3 queued) · ended well in 24h: 4 · quiet 5 of 12 chains"
    assert lines[10] == "board: http://127.0.0.1:8100/"
    assert card["detail"].count("· alert ") == 7 and "· alert 8" not in card["detail"], "eight lines, then the rest"

    quiet = needs.signal(needs.analyse({"chains": []}, {"queue": {"queued": 1}}, now=NOW), now=NOW)
    assert quiet["title"].startswith("Nothing waiting on you · ") and quiet["detail"] == (
        "in flight 0 · dead letters 0 (1 queued) · ended well in 24h: 0 · quiet 0 of 0 chains"
    )

    long = needs.signal(
        {**figures, "waiting": [{**waiting[0], "title": "t" * 120, "asked": ["y" * 200]} for _ in range(8)]},
        now=NOW,
        board="http://board",
    )
    assert len(long["detail"]) == 1800, "capped: a card has a ceiling on every chat platform"

    assert [needs._ago(seconds) for seconds in (-5, 0, 59, 60, 3599, 3600, 86399, 86400, 2 * 86400)] == [
        "0m",
        "0m",
        "0m",
        "1m",
        "59m",
        "1h",
        "23h",
        "1d",
        "2d",
    ]
