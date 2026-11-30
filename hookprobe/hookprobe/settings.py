"""Process configuration from the environment. One flat object, no layers."""

from __future__ import annotations

import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from hookprobe import automation


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _flag(name: str, default: bool) -> bool:
    """A boolean env var, with the off switches spelled the way people spell them.

    Unset means `default`, so a knob that ships ON stays on without the operator
    having to know it exists — and anything unrecognised also means `default`,
    because a typo must not quietly flip a security-adjacent behaviour.
    """
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _verify_default() -> int:
    """The verification window's default, from the module that owns the rule —
    imported lazily for the reason `_cooldown_default` gives."""
    from hookprobe.remediation import VERIFY_SECONDS

    return VERIFY_SECONDS


def _cooldown_default() -> int:
    """The remediation cooldown's default, from the module that owns the rule.

    Imported here rather than at the top because this module is the bottom of
    the import graph — `files` imports Settings, `remediation` imports `files` —
    so a top-level import is a cycle. The alternative is writing 900 twice, and
    a number with two homes is how the approvals page and the work board came to
    disagree about which proposals were still runnable.
    """
    from hookprobe import remediation

    return remediation.COOLDOWN_SECONDS


def _path_env(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else None


def _endpoint_host(base_url: str) -> str:
    """Host of ANTHROPIC_BASE_URL, or Anthropic's own when it is unset.

    Host only, never the path and never a query: a base URL is not supposed to
    carry a credential, and "not supposed to" is not a reason to render one.
    """
    host = urlsplit(base_url.strip()).hostname if base_url.strip() else ""
    return host or "api.anthropic.com"


@dataclass(frozen=True, slots=True)
class Settings:
    # Inbound: callers authenticate with a single bearer token (an
    # OpenClaw-dialect client presents its hooks token here). Empty = accept
    # anyone, which is a decision for a private compose network, never a
    # default to drift into.
    token: str

    # The bearer the AGENT holds, which is deliberately not the one above.
    #
    # The agent runs in this service's container and used to find
    # `HOOKPROBE_TOKEN` in its environment, because the run-rulings patrol has
    # it read `/v1/runs?unruled=1`. That token is the console's: it also opens
    # `PUT /v1/memory` (no shape check, unlike the suggestion path),
    # `PUT /v1/skills`, `/v1/system-prompt`, `POST /v1/remediations/{id}/approve`
    # and `POST /hooks/agent`, which spends money. An injected instruction that
    # reached a Bash step could use every one of them — recorded as a known
    # residual on 2026-09-02 and closed here.
    #
    # This one is refused on every method but GET (see `require_token`). Empty
    # HOOKPROBE_AGENT_TOKEN generates one per process: nothing to configure,
    # nothing on disk, and it rotates on restart. Set it only if something
    # outside the container needs the read-only surface.
    agent_token: str

    # Engine: which Claude model runs the investigation and how hard the
    # runtime caps it. max_turns is the hard loop budget backing the prompt's
    # soft "≤ 10 tool calls" discipline.
    model: str
    # Ceiling on engine turns in one investigation.
    max_turns: int
    # How many investigations may run at once.
    max_concurrent: int
    # Wall-clock budget for an investigation that does not ask for one.
    default_timeout_seconds: int
    # Ceiling on what a caller may ask for.
    max_timeout_seconds: int

    # Workspace: one persistent volume. Skills the agent distills live in
    # {workdir}/.claude/skills and survive across runs — that is the point.
    workdir: Path
    # MCP server config handed to the engine; empty means none.
    mcp_config: Path | None
    # Which MCP tools this instance may actually call, as a closed set —
    # `mcp__chat__chat_search_messages` or `mcp__chat__*` for a whole
    # server. EMPTY DENIES EVERY MCP TOOL, deliberately: mounting a server is
    # an act of plumbing, deciding what the agent may do with it is an act of
    # policy, and this component reads attacker-influenced text, so the two are
    # not allowed to be the same decision. A read-only server does not exist —
    # a chat server ships `send_message` beside `search_chat_records` — and without
    # this, "give it eyes" and "give it a mouth" were one mount. Enforced in
    # engine.py by a PreToolUse hook, the same mechanism as the bash guard, so
    # it does not depend on permission_mode.
    mcp_tools: frozenset[str]

    # Skill layers. setting_sources picks which filesystem layers the engine
    # loads: "project" = {workdir}/.claude (the distilled runbooks), "user" =
    # $HOME/.claude (a host library mounted read-only at
    # /data/home/.claude/skills). skills filters which discovered skills
    # enter the session ("" = engine default, "all", or comma-separated
    # names) — a mounted library of dozens would flood the context otherwise.
    setting_sources: tuple[str, ...]
    # Directory of skills the engine may load.
    skills: str

    # Operator methodology appended to the engine's own system prompt, read
    # fresh at every run (hot-editable). Unset falls back to the convention
    # path {workdir}/system-prompt.md when that file exists.
    system_prompt_append: Path | None
    # Named subagent roles (JSON: name -> {description, prompt, tools?,
    # model?, skills?}), the config-file twin of .claude/agents/*.md files.
    agents_config: Path | None

    # Where a finished run's report goes when an operator clicks "hand off",
    # and the credential for that one door. Both empty = the button is not
    # offered, which is the shipping default. It points at a PIPE door, never at
    # another node: see handoff.py for why one hop shorter would cost the whole
    # record of the handover.
    handoff_url: str
    # Signs that one delivery, timestamped, exactly like every other hop here.
    handoff_secret: str

    # Which posture the bash guard takes. `readonly` (default) is the
    # investigator's: mutating verbs are refused. `danger-only` is for a runner
    # an operator gave scoped WRITE credentials to — the verbs are allowed and
    # only the handful no credential scope can undo are not. An unknown value
    # falls back to readonly, because a typo in the variable that decides
    # whether a runner may write must fail closed.
    #
    # This is not what bounds such a runner. The credentials mounted into it
    # are; see guard.py for why an allowlist would be the wrong shape here.
    bash_guard: str
    # Whether the credentials are checked against that declaration at startup
    # (posture.py): `enforce` refuses to start a runner declared readonly whose
    # kubeconfig or AWS identity can mutate, `warn` starts and says so, `off`
    # skips the check. A declared boundary nobody measures is a README, so the
    # default is enforce; a writing posture that has declared no blast radius
    # is recorded rather than judged, and one that has declared is judged
    # exactly as a readonly node is (see `blast_radius` below).
    posture_check: str
    # Whether this service receives its own runs' OpenTelemetry (telemetry.py):
    # `on` points the CLI at `POST /otel/v1/{logs,metrics}` here, keeps a
    # per-run timing record under {workdir}/telemetry for the sessions page's
    # waterfall, and forwards every body untouched to OTEL_EXPORTER_OTLP_ENDPOINT
    # when one is set on the service; `off` leaves the CLI's exporter alone, as
    # before — telemetry goes wherever the container's OTEL_* say, or nowhere.
    telemetry_receiver: str
    # Who may continue an investigation by replying in its chat thread
    # (events.py, `kind: follow_up`): platform sender ids, `*` for anyone the
    # bridge forwards, empty for nobody — the default, because a reply in a
    # group is a paid turn anyone in the group can start, and that is a
    # decision an operator makes, not one a deployment drifts into.
    follow_up_senders: frozenset[str]

    # Loop hygiene (hygiene.py), all advisory — the security boundary stays the
    # bash guard plus read-only credentials.
    #   repeat_reminder_at: after N identical calls, remind the agent to change
    #                       approach. 0 disables.
    #   bash_timeout_ms / bash_max_timeout_ms: per-command deadlines handed to
    #                       the CLI (BASH_DEFAULT_TIMEOUT_MS / BASH_MAX_TIMEOUT_MS)
    #                       so one hung command cannot eat a whole run's wall
    #                       clock. The defaults match the CLI's own, so this is
    #                       a lever to tighten, not a behaviour change; 0 leaves
    #                       the CLI's default in place.
    repeat_reminder_at: int
    # Default timeout for one shell command the engine runs.
    bash_timeout_ms: int
    # Ceiling on what a single command may ask for.
    bash_max_timeout_ms: int

    # Auto-distill: how many runbooks a finished run may leave behind for the
    # next one, written by the service (never by the agent — see
    # hookprobe.inputs). A cap rather than a flag, because the cap is the
    # setting that matters: every runbook is prefix cost on every later run,
    # and there is no reviewer deciding when to stop. 0 keeps the loop manual,
    # which is the right default for a deployment nobody is watching.
    auto_distill_max: int

    # Consolidation: at this many accumulated cases, a runbook triggers one
    # agent run that drafts a curated procedure from the case pile. The draft
    # lands beside the manifest as a PROPOSAL and waits for review — approving
    # it is the operator action that replaces the pile. 0 disables. Each
    # trigger costs one model run, so the threshold is the budget lever.
    consolidate_at: int

    # Remediation executor gate: a file of full-match regexes, one per line,
    # hot-read at execution time. Deny by default — unset or empty means
    # proposals collect and nothing executes, which is the shipping posture.
    remediation_allowlist: Path | None

    # The blast radius a WRITING node declares about itself: one measured line
    # per entry, exactly as /v1/posture reports it. A `danger-only` runner is
    # allowed to write by design, so until this existed there was nothing for
    # `enforce` to compare its credentials against and it started with whatever
    # it held. Unset keeps that behaviour — an upgrade must not brick a node
    # that ran yesterday. Ignored under `readonly`, where the declaration is
    # "nothing" and already enforced.
    blast_radius: Path | None

    # The second gate, for steps the report itself called high risk: a `high`
    # step must full-match a pattern in BOTH files. Deny by default in the same
    # direction as the first — a high-risk step with no high-risk file is
    # refused, so arming remediation does not silently arm its worst half. The
    # risk label is the MODEL's, so this can only ever tighten: a step
    # mislabelled `low` is bounded by the ordinary allowlist and nothing here.
    remediation_high_risk_allowlist: Path | None

    # Remediation cooldown: seconds a target is left alone after a procedure has
    # acted on it. Unlike the allowlist this defaults ON, because it costs
    # nothing where remediation is unused and the thing it stops — a fix and its
    # rollback approved a minute apart — is reachable the moment remediation is
    # armed at all. 0 disables it, including the refusal to run two procedures
    # against one target at the same time.
    remediation_cooldown_seconds: int

    # How long an executed procedure waits for the condition to answer before
    # the board calls it held: a recovery inside the window (or after it)
    # holds it, a re-fire inside it says it did not hold, and the window
    # closing quietly holds it weakly and says so. Exit 0 alone verifies
    # nothing — the contract of 2026-08-31, landed 09-28. 0 turns it off.
    remediation_verify_seconds: int

    # Storm coalescing at the event door: a re-fire of the same alert (same
    # source + title, new event id) within this many seconds continues the
    # existing investigation instead of funding a new one. The judge's reuse
    # route already stops verdict storms; without this, every re-fire that
    # cleared the escalation bar still bought a full cold-start investigation
    # of a condition the previous session had already mapped. 0 disables.
    coalesce_window_seconds: int

    # The hookstack loop. event_secret verifies what the pipe delivers to
    # /hooks/event; return_url is where finished investigations from that
    # door report back (the pipe's probe-notify front door), signed with
    # return_secret. escalate_levels is the only judgement the investigator
    # makes about whether an event deserves a paid investigation — the pipe
    # stays content-blind on purpose.
    event_secret: str
    # The card-action door's own secret. Falls back to event_secret when empty,
    # so an existing deployment keeps one credential; when BOTH are empty the
    # door is unsigned, and `approve` is refused rather than left as the one
    # path by which a compromised run could execute an allowlisted procedure.
    action_secret: str
    # The one door findings go back to.
    return_url: str
    # Where the pipe's board is, as a BROWSER reaches it (not as this container
    # does): a run then links to the chain it belongs to. Empty = no link.
    relay_ui_url: str
    # Where this node can be reached from OUTSIDE, if anywhere. Empty by
    # default and empty on every deployment here: the nodes bind to loopback
    # behind the host firewall. It exists because a document meant to be read
    # by somebody else needs absolute URLs, and a node cannot honestly invent
    # one — see describe.py, and the status-write-back note, which is blocked on
    # this same missing fact.
    public_url: str
    # What a token costs on THIS gateway, per million, as the operator states
    # it. Empty (all zero) by default and on every deployment until somebody
    # sets them, because a rate nobody has confirmed is the failure this stack
    # spent a day making visible.
    #
    # With them set, a turn's cost is measured tokens times a stated rate —
    # arithmetic over two known things. Without them, `cost_usd` stays whatever
    # the runtime reported: the CLI's table for a model it is not billing, or
    # nothing at all on codex, which is what left a budget ceiling unable to
    # bind. See engine.price_tokens.
    #
    # A cache-WRITE rate is separate and defaults to the input rate: writes
    # cost at least as much as fresh input on every provider that charges for
    # them, and a deployment given three numbers should not have a fourth
    # invented for it silently.
    # Fresh input tokens, dollars per million, as this gateway charges them.
    price_in_per_1m: float
    # Tokens read back from the prompt cache — a tenth of fresh input here, so
    # pricing them as input over-states a cached turn tenfold.
    price_cache_read_per_1m: float
    # Tokens written INTO the cache. Defaults to the input rate: writes cost at
    # least fresh input wherever they are charged, and a rate nobody stated
    # should not be invented as zero.
    price_cache_write_per_1m: float
    # Output tokens, dollars per million.
    price_out_per_1m: float
    # Whether a run this process finds mid-flight at startup — left by a crash,
    # an OOM kill or a redeploy — is CONTINUED in its own engine session or
    # settled as a failure. On, because the alternative throws away everything
    # the interrupted attempt gathered and reports a failure the operator then
    # re-asks by hand. Off for a deployment that would rather no restart ever
    # spend money on its own; the run then fails and says why, as before.
    # Bounded either way: one resume per run, and the budget breaker still
    # applies, so a crash loop cannot become a spend loop.
    resume_interrupted: bool
    # Who this node is. A deployment runs several of these — an alert
    # investigator, a planner, a work runner — and until now they were
    # distinguishable only by port: every board said "hookprobe" and every
    # report came from "hookprobe". The name is the agent's identity wherever
    # work is listed; the role is the one line a person needs to know what it
    # is for.
    agent_name: str
    # One line saying what this agent is FOR, shown wherever its work is listed.
    # A name tells two nodes apart; a role tells a person which one should have
    # picked up the thing in front of them.
    agent_role: str
    # Outbound HMAC secret; signs the finding on its way back.
    return_secret: str
    # Where a retrospective condition ruling goes, and the credential for that
    # ONE door. Empty on either side means the feature is off and a patrol that
    # rules gets its markers stripped with nothing sent — see hookprobe.rulings
    # for why the agent does not post this itself.
    ruling_url: str
    # Signs the rulings this service posts to the judge.
    ruling_secret: str
    # Apply a suggested environment fact without waiting for a person, when its
    # SHAPE cannot act (hookprobe.suggestions._UNSAFE). On by default: the queue
    # was a dead end on a deployment where nobody answers, and everything the
    # check objects to still waits for a human.
    memory_auto_apply: bool
    # The declared ceiling per class of automation — see automation.py. A
    # class may do at most its tier; defaults preserve today's behaviour, so
    # this is inert until an operator writes a line. The scattered auto-apply
    # knobs (memory_auto_apply here, the remediation allowlist, escalate_levels)
    # operate UNDER it: a knob cannot grant what the tier does not permit.
    automation_tiers: dict[str, str]
    # Severities that may wake a person, as a comma-separated list.
    escalate_levels: frozenset[str]
    # Path to a file of full-match regexes over alert TITLES this node declines
    # at its event door — the families it has no instrument for; unset = decline
    # nothing. One per line, `#` comments, hot-read on every event like the
    # remediation allowlist, and it fails OPEN on a bad line: a typo must not
    # silently stop every investigation. Rule-driven escalations only — a run a
    # person opened from chat is never declined, and /hooks/agent is untouched.
    # Measured before it existed (2026-09-14): the platform upstream had excluded
    # four families from investigation because the investigator cannot reach
    # their cloud account, and the pipe's own escalation leg then funded twenty
    # investigations of one of them in a week, 70% of the investigator's spend.
    decline_patterns: Path | None
    # Session-key prefixes that mark a run SYNTHETIC — a drill, a by-hand check,
    # a wiring test — so it is kept out of the books: no runbook is distilled
    # from it, it anchors no re-fire answer and vouches for nothing, and the
    # weekly page and the work board leave it out. Comma-separated. Three of the
    # twenty runbooks on the production shelf were distilled from such runs.
    synthetic_key_prefixes: frozenset[str]
    # The closed vocabulary this instance is allowed to CONCLUDE with, so a
    # report can steer the next hop instead of only being read. Empty (default)
    # is off. The set is declared by the operator and the agent picks from
    # inside it — never free text, because a routing key decides where money is
    # spent and this is the component that reads attacker-influenced prose. See
    # .agents/notes/implemented/2026-09-04-an-investigator-verdict-may-steer-a-route-from-a-closed-set.md
    verdicts: frozenset[str]

    # The budget breaker, guarding the only path that spends money without a
    # human asking: once the window's recorded spend reaches budget_usd, the
    # event door refuses NEW investigations (each refusal still reports
    # itself through the hookstack loop). 0 disables. Operator-driven doors
    # (/hooks/agent, continue, the UI) are never gated.
    budget_usd: float
    # Window the spend ceiling is measured over.
    budget_window_hours: float
    # Whether the breaker above also refuses NEW sessions on /hooks/agent. The
    # door was declared operator-driven and left ungated — true when a person
    # types the trigger, false on the deployment where a platform fires it from
    # webhooks: that door was the one actually spending, unguarded. Off by
    # default because a human's explicit request should not bounce off a meter;
    # turn it on where the caller is a machine.
    budget_gates_agent_door: bool

    # How long a standing not_worth_it ruling may keep answering a condition
    # from its runbook instead of starting a paid engine run. The weekly patrol
    # refiles rulings it can still defend, so 14 tolerates one missed patrol;
    # 0 turns the gate off entirely.
    ruling_ttl_days: int
    # A ruled-useless condition still gets a REAL investigation this often —
    # the evidence behind a ruling goes stale, and a gate that never re-checks
    # would keep citing last month's case files at this month's incident.
    ruling_reverify_days: int

    # How long a condition whose last REAL investigation a person ruled USEFUL
    # may answer a re-fire from that runbook instead of paying for a cold-start,
    # 0 = off (the default). The other side of ruling_ttl_days: that one answers
    # conditions ruled NOT worth investigating; this answers ones that WERE and
    # whose runbook a person vouched for by pressing useful. It never silences —
    # the re-fire still delivers a card, marked answered-from-runbook and $0,
    # with the procedure and a note to force a real run if it looks different —
    # so it trades an automatic re-investigation for a known answer, visibly and
    # reversibly. A useless ruling withdraws the runbook (its SKILL.md is gone),
    # so a condition that stopped being understood stops being answered this way;
    # once the window lapses a real run reverifies and, if ruled useful again,
    # refreshes it. Off by default because answering a worth-it condition from a
    # runbook is a stronger claim than declining a not-worth-it one.
    runbook_answer_days: int

    # Hours after a REAL investigation of a condition during which a re-fire at
    # the same level, with no recovery recorded between, is answered from that
    # investigation's report at $0 instead of buying a cold start; 0 = off (the
    # default). The third $0 path, and the one that waits for no ruling: the TTL
    # path above needs a standing not_worth_it and the vouched path needs a
    # useful press on the last real run, and on the deployment this was measured
    # on (2026-09-14) both verdicts arrive days after the money is spent — one
    # SES condition re-fired every four hours through a day, six cold starts
    # reached one finding, and the patrol's `useful` landed two days later. The
    # coalesce window (minutes) never sees a four-hour cadence. Bounded: at most
    # `service._REFIRE_ANSWER_MAX` answers per real run, a runbook answer never
    # anchors the next, a changed level or a recovery ends the licence, and
    # `{"force": true}` bypasses it. Never a silence — the re-fire still delivers
    # a card, marked $0 and answered_from_runbook, naming the run it answered from.
    refire_answer_hours: int

    # Volume retention (days): case files and engine transcripts older than
    # this are pruned daily. 0 keeps everything — the case files are the
    # agent's episodic memory, so deletion is a choice, never a surprise.
    retention_days: int
    # Scratch retention (days): the agent subprocess's TMPDIR ({workdir}/scratch)
    # and the CLI's own transport logs under $HOME/.cache are pruned daily when
    # older than this, whatever `retention_days` says — downloads and debug
    # traffic, not the agent's memory. 0 keeps them.
    scratch_days: int

    # Direct self-alarm, around the pipe: report returns that exhaust their
    # retries, a run failing in a way every run here would, the hourly
    # selftest, and a transient failure that recurs three runs in a row. It
    # posts straight to a bot/collector URL, touching nothing that failed.
    alarm_url: str
    # Floor between two alarm sends, so a storm cannot page repeatedly.
    alarm_min_interval_seconds: int

    # How often the node demonstrates its own boundaries (`/v1/selftest`) and
    # tells the alarm channel when one does not hold. Defaults ON: it spends
    # nothing, runs no model, and an endpoint nobody calls has never caught
    # anything. 0 disables the watch; the endpoint stays callable either way.
    selftest_every_seconds: int

    # Address the service binds to.
    host: str
    # Port the service listens on.
    port: int

    @classmethod
    def load(cls) -> Settings:
        mcp = os.environ.get("HOOKPROBE_MCP_CONFIG", "").strip()
        levels = os.environ.get("HOOKPROBE_ESCALATE_LEVELS", "critical,high")
        sources = tuple(
            part.strip()
            for part in os.environ.get("HOOKPROBE_SETTING_SOURCES", "project").split(",")
            if part.strip() in ("user", "project", "local")
        )
        runtime = (os.environ.get("HOOKPROBE_RUNTIME") or "").strip().lower() or "claude"
        # On `external` no model runs here, so there is none to name and no
        # endpoint it is reached at: left alone, every card from such a node
        # would say `claude-opus-5 · api.anthropic.com` about a report written
        # somewhere else by something this node cannot see.
        outside = runtime == "external"
        return cls(
            token=os.environ.get("HOOKPROBE_TOKEN", ""),
            agent_token=os.environ.get("HOOKPROBE_AGENT_TOKEN", "") or secrets.token_urlsafe(24),
            model=os.environ.get("HOOKPROBE_MODEL", "external" if outside else "claude-opus-5"),
            model_endpoint="" if outside else _endpoint_host(os.environ.get("ANTHROPIC_BASE_URL", "")),
            runtime=runtime,
            external_offer_seconds=max(1, _int("HOOKPROBE_EXTERNAL_OFFER_SECONDS", 300)),
            codex_binary=os.environ.get("HOOKPROBE_CODEX_BINARY", "").strip() or "codex",
            codex_python=os.environ.get("HOOKPROBE_CODEX_PYTHON", "").strip() or sys.executable or "python3",
            codex_config=_path_env("HOOKPROBE_CODEX_CONFIG"),
            pi_binary=os.environ.get("HOOKPROBE_PI_BINARY", "").strip() or "pi",
            pi_python=os.environ.get("HOOKPROBE_PI_PYTHON", "").strip() or sys.executable or "python3",
            pi_config=_path_env("HOOKPROBE_PI_CONFIG"),
            pi_provider=os.environ.get("HOOKPROBE_PI_PROVIDER", "").strip(),
            max_turns=max(1, _int("HOOKPROBE_MAX_TURNS", 32)),
            max_concurrent=max(1, _int("HOOKPROBE_MAX_CONCURRENT", 2)),
            default_timeout_seconds=max(1, _int("HOOKPROBE_DEFAULT_TIMEOUT_SECONDS", 900)),
            max_timeout_seconds=max(1, _int("HOOKPROBE_MAX_TIMEOUT_SECONDS", 1800)),
            workdir=Path(os.environ.get("HOOKPROBE_WORKDIR", "/data")),
            mcp_config=Path(mcp) if mcp else None,
            mcp_tools=frozenset(
                part.strip() for part in os.environ.get("HOOKPROBE_MCP_TOOLS", "").split(",") if part.strip()
            ),
            setting_sources=sources or ("project",),
            skills=os.environ.get("HOOKPROBE_SKILLS", "").strip(),
            system_prompt_append=_path_env("HOOKPROBE_SYSTEM_PROMPT_APPEND"),
            agents_config=_path_env("HOOKPROBE_AGENTS_CONFIG"),
            repeat_reminder_at=max(0, _int("HOOKPROBE_REPEAT_REMINDER_AT", 3)),
            handoff_url=(os.environ.get("HOOKPROBE_HANDOFF_URL") or "").strip(),
            handoff_secret=os.environ.get("HOOKPROBE_HANDOFF_SECRET") or "",
            bash_guard=(os.environ.get("HOOKPROBE_BASH_GUARD") or "").strip().lower() or "readonly",
            posture_check=(os.environ.get("HOOKPROBE_POSTURE_CHECK") or "").strip().lower() or "enforce",
            telemetry_receiver=(os.environ.get("HOOKPROBE_TELEMETRY_RECEIVER") or "").strip().lower() or "on",
            follow_up_senders=frozenset(
                part.strip() for part in os.environ.get("HOOKPROBE_FOLLOW_UP_SENDERS", "").split(",") if part.strip()
            ),
            bash_timeout_ms=max(0, _int("HOOKPROBE_BASH_TIMEOUT_MS", 120000)),
            bash_max_timeout_ms=max(0, _int("HOOKPROBE_BASH_MAX_TIMEOUT_MS", 600000)),
            auto_distill_max=max(0, _int("HOOKPROBE_AUTO_DISTILL_MAX", 0)),
            ruling_ttl_days=max(0, _int("HOOKPROBE_RULING_TTL_DAYS", 14)),
            ruling_reverify_days=max(1, _int("HOOKPROBE_RULING_REVERIFY_DAYS", 7)),
            runbook_answer_days=max(0, _int("HOOKPROBE_RUNBOOK_ANSWER_DAYS", 0)),
            refire_answer_hours=max(0, _int("HOOKPROBE_REFIRE_ANSWER_HOURS", 0)),
            coalesce_window_seconds=max(0, _int("HOOKPROBE_COALESCE_WINDOW_SECONDS", 1800)),
            consolidate_at=max(0, _int("HOOKPROBE_CONSOLIDATE_AT", 5)),
            remediation_allowlist=_path_env("HOOKPROBE_REMEDIATION_ALLOWLIST"),
            blast_radius=_path_env("HOOKPROBE_BLAST_RADIUS"),
            remediation_high_risk_allowlist=_path_env("HOOKPROBE_REMEDIATION_HIGH_RISK_ALLOWLIST"),
            remediation_cooldown_seconds=max(0, _int("HOOKPROBE_REMEDIATION_COOLDOWN_SECONDS", _cooldown_default())),
            remediation_verify_seconds=max(0, _int("HOOKPROBE_REMEDIATION_VERIFY_SECONDS", _verify_default())),
            event_secret=os.environ.get("HOOKPROBE_EVENT_SECRET", ""),
            action_secret=os.environ.get("HOOKPROBE_ACTION_SECRET", ""),
            return_url=os.environ.get("HOOKPROBE_RETURN_URL", "").strip(),
            relay_ui_url=os.environ.get("HOOKPROBE_RELAY_UI_URL", "").strip().rstrip("/"),
            public_url=os.environ.get("HOOKPROBE_PUBLIC_URL", "").strip().rstrip("/"),
            price_in_per_1m=_float("HOOKPROBE_PRICE_IN_PER_1M", 0.0),
            price_cache_read_per_1m=_float("HOOKPROBE_PRICE_CACHE_READ_PER_1M", 0.0),
            # Defaults to the input rate rather than to zero: a write charged at
            # nothing would be the same lie as a zero cost with tokens behind it.
            price_cache_write_per_1m=_float(
                "HOOKPROBE_PRICE_CACHE_WRITE_PER_1M", _float("HOOKPROBE_PRICE_IN_PER_1M", 0.0)
            ),
            price_out_per_1m=_float("HOOKPROBE_PRICE_OUT_PER_1M", 0.0),
            resume_interrupted=(os.environ.get("HOOKPROBE_RESUME_INTERRUPTED", "on").strip().lower() != "off"),
            agent_name=os.environ.get("HOOKPROBE_AGENT_NAME", "").strip()[:60] or "hookprobe",
            agent_role=os.environ.get("HOOKPROBE_AGENT_ROLE", "").strip()[:160],
            return_secret=os.environ.get("HOOKPROBE_RETURN_SECRET", ""),
            ruling_url=os.environ.get("HOOKPROBE_RULING_URL", ""),
            ruling_secret=os.environ.get("HOOKPROBE_RULING_SECRET", ""),
            memory_auto_apply=_flag("HOOKPROBE_MEMORY_AUTO_APPLY", True),
            automation_tiers=automation.parse_tiers(os.environ.get("HOOKPROBE_AUTOMATION_TIERS", "")),
            escalate_levels=frozenset(part.strip().lower() for part in levels.split(",") if part.strip()),
            decline_patterns=_path_env("HOOKPROBE_DECLINE_PATTERNS"),
            synthetic_key_prefixes=frozenset(
                part.strip()
                for part in (os.environ.get("HOOKPROBE_SYNTHETIC_KEY_PREFIXES") or "manual:,drill:").split(",")
                if part.strip()
            ),
            verdicts=frozenset(
                part.strip().lower() for part in os.environ.get("HOOKPROBE_VERDICTS", "").split(",") if part.strip()
            ),
            budget_usd=max(0.0, _float("HOOKPROBE_BUDGET_USD", 0.0)),
            budget_window_hours=max(0.1, _float("HOOKPROBE_BUDGET_WINDOW_HOURS", 24.0)),
            budget_gates_agent_door=_flag("HOOKPROBE_BUDGET_GATES_AGENT_DOOR", False),
            retention_days=max(0, _int("HOOKPROBE_RETENTION_DAYS", 0)),
            scratch_days=max(0, _int("HOOKPROBE_SCRATCH_DAYS", 7)),
            alarm_url=os.environ.get("HOOKPROBE_ALARM_URL", "").strip(),
            alarm_min_interval_seconds=_int("HOOKPROBE_ALARM_MIN_INTERVAL_SECONDS", 600),
            selftest_every_seconds=max(0, _int("HOOKPROBE_SELFTEST_EVERY_SECONDS", 3600)),
            # Bind-all is the right default inside a container; every compose
            # in this repo maps the host side to loopback where it matters.
            host=os.environ.get("HOOKPROBE_HOST", "0.0.0.0"),  # nosec B104
            port=_int("HOOKPROBE_PORT", 8088),
        )

    # WHERE that model name is sent. Host only, derived from ANTHROPIC_BASE_URL.
    #
    # `model` is the name REQUESTED, not the one served, and the SDK cannot tell
    # us the difference: an Anthropic-compatible gateway accepts `claude-opus-5`
    # and maps it to its own model server-side, so `model_usage` keys and their
    # `canonicalModel` both just echo what was sent. Measured on this deployment
    # — 30k input tokens billed under `claude-opus-5` against open.bigmodel.cn.
    #
    # So the honest thing to show beside a model name is its destination, which
    # needs no guessing. Without it a board reading `opus-5` means Anthropic to
    # every reader, and has meant DeepSeek and then BigModel here.
    model_endpoint: str = "api.anthropic.com"

    # WHICH runtime runs a turn. "claude" is the SDK adapter this service grew
    # up on; "codex" drives the Codex CLI; "pi" the pi CLI. The Runtime Contract
    # on service.Engine says what a value here has to supply, and two of its
    # five obligations are invisible in the type — a runtime that cannot gate a
    # tool before it runs cannot be run under `readonly` whatever it is called.
    # "replay" is not a runtime: it is the rehearsal, a recorded investigation
    # played back with no model behind it — the quickstart's default, and
    # never a node that holds a credential worth investigating with.
    # "external" drives nothing either: the turn is offered to an investigator
    # outside this node, through the operator's door, and its report is taken
    # as that investigator's word (engine_external.py).
    runtime: str = "claude"
    # How long an `external` turn stays on offer before the run fails for want of a taker, in seconds.
    # Only the offer: once somebody has taken it, the run's own timeout is the
    # bound, as it is for every runtime.
    external_offer_seconds: int = 300
    # Codex only. The binary; the interpreter its hooks are spawned with, which
    # must be able to import hookprobe because the gate IS hookprobe; and the
    # operator's provider config, copied into the home this node owns rather
    # than written to, so credentials stay in the operator's file.
    codex_binary: str = "codex"
    # The interpreter the Codex adapter spawns its tool gate with. It must be
    # able to import hookprobe, because the gate IS hookprobe; a node whose gate
    # cannot start refuses to run rather than running without one.
    codex_python: str = "python3"
    # The Codex provider config copied into the home this node owns. Read, never
    # written: an operator's credentials stay in the operator's file.
    codex_config: Path | None = None
    # pi only. The binary; the interpreter its gate extension shells out to,
    # which must import hookprobe; the operator's pi config directory, whose
    # models.json and auth.json are copied into the home this node owns; and
    # which provider in that config serves the model.
    pi_binary: str = "pi"
    # The interpreter the pi gate extension spawns. Same requirement as the
    # Codex one: it has to be able to import hookprobe, because the gate is
    # hookprobe.
    pi_python: str = "python3"
    # The operator's pi configuration directory, read and never written.
    pi_config: Path | None = None
    # Which provider in that configuration serves this node's model.
    pi_provider: str = ""
