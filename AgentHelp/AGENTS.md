# EhBot — Agent Notes


**Read this file, then the topic file the task touches.** It used to hold
everything and reached 132 KB, which the instruction budget truncated before an
agent reached the rules at the bottom -- so the parts are now separate and this
file stays short enough to be read whole.

| File | What it is | Read it when |
|------|------------|--------------|
| `AgentHelp/PHASES.md` | One line per phase, with a pointer into `progress.md` | **First**, every session |
| `AgentHelp/progress.md` | The detailed log; bottom-up for current state | After PHASES |
| `AgentHelp/ARCHITECTURE.md` | Module map and the architecture rules | Touching modules, routing, queue, UI |
| `AgentHelp/INVARIANTS.md` | Business rules of the pipeline (approve → download → pack) | Touching review, downloads, archiving |
| `AgentHelp/TESTING.md` | Test facts, environment traps, historical baselines | Writing or debugging tests |
| `AgentHelp/HISTORY.md` | Phase handoffs and acceptance paragraphs | When a phase's rationale is unclear |
| `AgentHelp/EHBot.md` | Requirements spec | Product questions |
| `AgentHelp/*_PROPOSAL.md` | Per-feature design records | The feature the task belongs to |

## Working agreement: plan first, then implement

**Non-negotiable workflow for this repository.** A task is not started from the
prompt alone:

1. **Write a proposal first.** For any change that adds or changes operator-visible
   behaviour, write the design to `AgentHelp/<FEATURE>_PROPOSAL.md` before writing
   product code: the requirement, the current behaviour, the chosen design, the
   alternatives considered, the interface/page impact, the migration, the test
   plan, and the documentation that must change.
2. **Stop for review.** Present the proposal and wait for the operator's explicit
   go-ahead. The operator asked for this by name (2026-10-01): 「先寫方案後開工，
   審閱之後再動手」. Do not implement "while waiting" — the review is the gate.
3. **Implement only after approval**, one phase = one commit, proposal and code
   and tests and `progress.md` / `PHASES.md` / `README.md` / `docs/USAGE.md`
   together. A proposal that ends up as `*_PROPOSAL.md` stays beside the code it
   describes.
   After each phase passes its acceptance checks, stage only that phase's changes
   and immediately create its local commit before starting the next phase. Review
   the staged diff first; record the resulting SHA in the handoff. Staging alone
   does not complete delivery. If the commit fails, record the reason and keep
   the phase marked as awaiting commit. Local phase commits are authorized by the
   operator (2026-10-15); pushing, releasing and deploying remain separate actions.

This applies to the agent docs too: a change to these notes is itself a small
proposal-and-review step when it is not part of an approved phase.

## Session start

- Run `codegraph sync` (from the repository root) before touching code. It keeps
  the local symbol/graph index in `.codegraph/` fresh, which is what makes
  `codegraph search` / `codegraph symbols` / `codegraph deps` a fast way to find
  an implementation instead of grepping. `.codegraph/` is git-ignored and stays
  local. The CLI is `@lzehrung/codegraph` (installed via npm), and the Codex
  skill/MCP entry was written by `codegraph install codex`.
- Read `PHASES.md` for the current phase, then the matching R-entry in
  `progress.md` before changing anything in the area it covers.

## Environment

**Host note:** this checkout is currently run on a **Linux container**, so
`.venv/bin/python` (not `.venv\Scripts\python.exe`), `bash`, `rg` and the
POSIX toolchain are what apply; the `codegraph` CLI and npm are available. The
PowerShell notes below are the operator's **Windows** host, kept because a
change must run on both. When they disagree about a command's spelling, trust
the Linux form on this host.

### Windows / PowerShell 5.1 host

These are not preferences; each one silently corrupts output or wastes a cycle.

**Never write Chinese text directly through the shell.** The console input
encoding is GB2312, so redirection and here-strings mangle it. Write files as
UTF-8 without BOM:

```powershell
$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($path, $text, $enc)
```

Read with `[System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)`,
or `Get-Content -Encoding UTF8`.

**Editing Python/CSS reliably:** write a patch script to `$env:TEMP\x.py` using
the UTF8Encoding call above, then run it with `.\.venv\Scripts\python.exe`.
Inside the script read via `io.open(p, encoding="utf-8")`, write via
`io.open(p, "w", encoding="utf-8", newline="\n")`, and `assert old in src`
before replacing so a failed match is loud rather than silent.

**Python:** always `.\.venv\Scripts\python.exe`. There is no `uv` module.
Printing non-ASCII from `python -c` raises `UnicodeEncodeError` unless you set
`$env:PYTHONIOENCODING="utf-8"` — easier to write output to a temp file and
`Get-Content -Encoding UTF8` it.

**`rg.exe` is not usable** (access denied). Use `Select-String`. Note it has no
`-Recurse`; pipe from `Get-ChildItem -Recurse -Include *.py`.

**`.git` is read-only to the sandbox.** `git add`/`commit` need escalated
permissions. `git status --short` works but prints a harmless
`.config/git/ignore: Permission denied` warning.

**`data/private/` is unreadable**, so bare `Get-ChildItem -Recurse` from the
repo root fails partway. Scope recursive listings to `app`, `tests`, etc.

## Documentation sync is part of the change

Docs drift because nobody treats them as part of the diff. In this repo they are. A
change is not done until the operator-facing and agent-facing records say what the
code now does:

- **`README.md` + `docs/USAGE.md` follow user-visible behavior.** Feature lands →
  describe it there; behavior changes → edit the paragraph; a feature is deleted →
  delete its paragraph. Leaving a stale paragraph ("regex auto-approval",
  "`LOG_ACCESS` env var", "五个域的页面") is recorded as a defect, because a doc
  that states a false thing is worse than one that stays silent. Tables with
  environment variables or page names are the highest-drift surface; check them
  explicitly.
- **`AgentHelp/progress.md` gets one R-entry per phase**, appended, following the
  neighboring entries' shape: the phase title and version/date, what changed (with
  the *why* for anything an operator or future agent would otherwise "fix"), the
  verified result, and the new test baseline. R-numbers are never reused; gaps are
  explained in the entry.
- **One phase is one commit.** The code, its tests, and every documentation edit
  above -- including the `AgentHelp/progress.md` R-entry and the new image digest
  -- land in a single commit: a one-line title and an empty body. A separate
  `docs:` follow-up commit was tried and the operator rejected it; the record
  belongs beside the change it describes, and a digest that only exists after
  `docker buildx --push` is not a reason to split the phase in two.
- **`AgentHelp/AGENTS.md` baselines stay live.** When a suite run moves the
  collected count, that line and the per-phase chain update in the same change.
  The test baseline is the cheapest lie detector in the repo: it has caught two
  stale numbers already.
- When a change touches none of the above (pure internal refactor), say so in the
  commit message — "no doc change" is a statement of consideration, not an ad-lib.


