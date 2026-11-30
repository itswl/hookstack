---
title: The leash page holds the leash, and takes the key from the browser's own prompt — never from a form
status: implemented
date: 2026-11-30
scope: hookstack
---

## Decision

The operator's door serves one page at `GET /`: who may act, on what, and what
was done. It is a list, not a board — server-rendered, no script, nothing to
install — and a person holding the admin key can do on it the two things the
command line lets them do: put one grant at one rung, and revoke an agent.
Making an agent, and reissuing a lost token, stay on the command line.

The page takes the key two ways. A client sends it in a header. A browser
cannot put a header on a navigation, so the page asks with the browser's own
prompt (`WWW-Authenticate: Basic`): any name, and the key as the password. That
envelope opens this one route and nothing else.

The page's forms carry no key. They carry a seal — a random value of this
process, put on the page and required by the post — so another site cannot
make a visitor's browser submit one.

## Why

The first version of the page was read-only, on the reasoning that a form on a
page must never carry the admin key. That kept the key off the page and left
the emergency stop on a command line. The operator reads this stack on a phone;
"stop this agent now" belongs on the page whose record calls for it, not in a
terminal nobody has open at that moment. Read-only was the safer choice for
the page and the worse one for the person.

With the browser's prompt carrying the key, the page never needs to hold it:
the browser attaches it, the form carries a seal, and the key is in no
address, on no page and in no field. The seal is needed because a form that
posts on the strength of credentials the browser attaches is exactly what
another site would try to submit.

The envelope is confined to the page on purpose. An operation still wants the
key in a header, as every client sends it; letting `Authorization: Basic` open
the whole door would have widened every route for one page's convenience.

**The body is read by hand.** Four fields, URL-encoded. The form library the
framework would use is a fifth runtime dependency, and the door is built to
stay at four.

**An emergency stop behind a disclosure.** Revoke is final for a name — a name
is never reused, live or revoked — so its button sits closed inside a
`details` element: one deliberate tap to open, one to press, and no script.

## Consequences

Easy: a person opens one address, answers the browser's prompt, and sees each
agent's rungs, the record of who moved them, what is waiting, what was done
and why — and can lower a rung or stop an agent where they stand.

Read back in a real browser: the prompt answered, a grant moved from the page's
own form, the agent stopped from the second one, and the key on no page.

To watch: the seal is of one process. Two door processes behind one address
would each issue their own, and a page from one would fail its seal on the
other — a 400 that says so, not a silent refusal. And a time on the page is
the container's: each time column names its zone, because a time without one
is a guess.
