---
title: A name an operation is given is a name, never a path to another door
status: implemented
date: 2026-11-30
scope: hookstack
---

## Decision

The operator's door sends no call whose path would open a door other than the
one its operation wrote. One check, at the one place every call to a service
leaves from (`Stack._call`): a path with a `..` or `.` step, a `?`, a `#`, a
`%`, a backslash or a control character in it is not sent, and the caller is
answered in words — "not sent: a name given here would have made this a call
to another door".

It is answered as a 400, the status a service's own refusal of an argument
has. So a write is `refused` and on the agent's record, target as it was
written; a read is an HTTP 400 and, over MCP, an error that says `refused`
where it used to say `unreachable`; a read that gathers (`get_brief`) lists it
among its problems and answers the rest.

The closed list of read paths refuses a segment of dots alone in its own
words, before any call (`catalogue._SEGMENT`).

## Why

The door writes each call as a path with the caller's argument inside it —
`/v1/skills/{name}`, `/v1/runs/{session}/ruling` — and the HTTP client resolves
a `..` step and cuts a path at `?` or `#` before it sends. Nothing stood
between the two. Measured on the door as it shipped that morning:

    forget_skill  node=probe  name=../agents/reviewer

looked the "runbook" up at `/v1/agents/reviewer`, found it, and deleted it:
the investigator's role of that name, through a door the catalogue has never
offered, with a grant (`memory`) a person gave for runbooks. The answer said
`acted`. The same shape let any reader walk `get_trace` and `get_brief` out of
the closed list of read paths, and let `read` take one step up from any
placeholder, because `..` is made of characters a segment may hold.

Most operations were already safe by an accident of their read side: a
proposal is found by its id in a listing, a run's doors answer one method
each. An accident is not a boundary, and the next operation would not have
had it.

**At the call, not at each argument.** A rule on arguments needs a list of
which arguments reach a path, and the list is one more thing to forget on the
next operation. Every call leaves through one function; the rule is there, so
an operation cannot be written that goes around it.

**Refused, not repaired.** The door could percent-encode a name and send it.
Then `..` is still a step, the server decodes `%2F` back into a slash before
it routes, and the door would be guessing what a name with a `?` in it was
meant to be. No name on this stack needs any of those characters: a session
key, a proposal id, a runbook, an `hr-` handle.

## Consequences

Easy: an operation added tomorrow inherits this. `hookstack/tests/test_paths.py`
holds the chain that got through, eleven shapes of a steering name against six
calls, the names that still travel (a runbook with a slash, a title in
Chinese, a name with a space), and each part of the rule failing a test when
it is taken out.

Changed for callers: a service's own 400 on a read now reaches the caller as a
400 and not a 502. It was always the caller's argument.

To watch: a session key a sender chose that holds `?`, `#` or `%` cannot be
reached through the door — it could not before either, since the path was cut
there, but now the answer says why. And this is the door's rule about its own
calls. It is not a claim about what a node does with a name once it has one.
