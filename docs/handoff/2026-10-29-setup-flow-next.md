# Handoff 2026-10-29: setup-flow fixes (designed) and everything else pending

Previous: `2026-10-26-slower-tests-done.md` (slower tests merged into main and pushed, `fc753a8`).

## What happened
- **User feedback** (2026-10-29), three problems:
  1. `sources fetch` reports "cannot reach the daemon: timed out", and nothing gets fetched.
  2. `config init` and `doctor` are green with no enterprise, and miss the `~/odoo/<v>/{odoo,enterprise,
     design-themes}` layout.
  3. A repo depending on `psae-internal` needs `submodules = true`, and nothing says so.
- **Causes confirmed in the code**, each with file references in the design ("What the code does today"):
  - `POST /sources/fetch` is synchronous: a serial `git fetch` per source, no timeout, no prompt guard, against a
    30 s CLI timeout.
  - The daily fetcher has no lock against it.
  - `layout.detect` knows only `<root>/odoo-<v>` names.
  - Doctor never requires enterprise.
  - An uninitialized submodule gives a generic "module 'X' … is not available" error. The submodule warning
    sits in a separate message.
- **Design written**, builder-checked (10 questions, all settled in the doc), and **awaiting the user's approval**:
  `docs/superpowers/specs/2026-10-29-setup-flow-design.md`. Its last section lists the agent's calls for the user to
  check.

## Next: setup-flow work (after the user approves the design)
Write one plan per part with superpowers:writing-plans. The order, from the design:

| # | Part | Size | What done looks like |
|---|---|---|---|
| 1 | **A. Fetch as a background job** | M | `sources fetch` shows each repo as it finishes and exits 0/1. A daemon without an SSH agent fails fast with the hint. The daily tick and the API never overlap. A restart marks a running job `interrupted`. The busy/unresponsive messages replace "cannot reach". |
| 2 | **D. Missing dependencies explained** | S | One error per missing module, naming an initialized or uninitialized submodule as the (possible) provider, with the runbot consequence (build 801228). `doctor --repo` fails the same way instead of "not needed". |
| 3 | **C. Doctor** | S–M | Enterprise missing is a FAIL; design-themes is a WARN; `ls-remote` checks each remote without prompts; `/health` has `ssh_agent`, and doctor warns when the daemon lacks the shell's agent. |
| 4 | **B. Discovery in `config init`** | M–L | Content-based detection (release.py, web_enterprise, theme_common), enterprise version from path/branch/sibling, the conflict table, the real remote in `branch`, venv lookup, design-themes found but not written, the closing doctor checks. |
| 5 | **E. First-run docs** | S | "First run" in `docs/guide.md`, README link, and one "next:" line from every setup command. |

Testing notes:
- The sandbox cannot reach GitHub. Use local bare repos as remotes, and fake `GIT_SSH_COMMAND` scripts for
  "slow" and "prompting" remotes.
- Fake trees for each discovery layout.
- Manual check outside the sandbox: `sources fetch` on the user's real config, and a daemon started from
  `env -u SSH_AUTH_SOCK`.

## Other pending items (from `docs/backlog.md`, by value)
1. **Excluded tests refresh** ("From the runbot source"): rebuild `DEFAULT_EXCLUDE_TESTS` from recent psxrunbot
   build logs with `odoo-ci config exclusions <log>`. Needs build logs from the user; 16.0's list is from
   2026-10-01.
2. **Slower-tests minors** (2026-10-26 review):
   - run lists embed the whole `slower` list (add `slower_count` to lists);
   - the CLI has no "… N more" line;
   - same-name classes print the same name.
3. **Runs perf minors** (2026-10-22 reviews):
   - a `full` reuse still pays `ensure_head` when the head template was evicted;
   - `--full` exports the unused base tree;
   - a cold index of every module takes 27 s, and client modules are parsed twice;
   - single-worker runs always clone.
   Measure before changing.
4. **2026-10-23 deferred**:
   - pre-commit home is never `gc`'d;
   - doctor's "uncommitted path" wording also counts export-ignored files;
   - inherited views without `model` resolve one level only;
   - rule (g') does not follow models a reported model reads;
   - `watch` keeps waiting for a held baseline;
   - a carried reference's `odoo_update` is never cleared;
   - impact-map recall is not measured.
5. **Slower tests, left**: setUpClass counts; at_install tests uncounted; thresholds measured on 18.0 aimshee only.
6. **Watch items** (no work until something changes):
   - psxrunbot's post_install `/module` list;
   - the venv's Python version vs the image's;
   - cross-module test bases (1 tagged base in 9 cases);
   - Starlette's deprecation warning.
7. **Needs other people**: client submodules on psxrunbot need the psxrunbot admins (trigger dependencies,
   backlog "Submodules"). Then the odoo-ci mode that mounts `psae-internal` at its branch head.

## Housekeeping
- Ten 0-byte read-only files appeared untracked in the repo root on 2026-10-26 (`.bashrc`, `.gitconfig`,
  `.idea`, …), probably sandbox placeholders. Not deleted; the user may remove them.
- `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`'s phase list still shows phases 4–6 without "Done" although
  the roadmap ticks them. Fix it when touching the spec.

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md, docs/handoff/2026-10-29-setup-flow-next.md and
docs/superpowers/specs/2026-10-29-setup-flow-design.md. Ask the user to approve the setup-flow design (or apply their
changes) and to check the "Calls made by the agent" list. Then write the plan for part A (fetch as a background
job) with superpowers:writing-plans and wait for the user's choice of execution. Parts D, C, B, E follow in that
order. Other pending items are listed in the handoff.
```
