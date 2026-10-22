# Template Build Checks and "No Network on Runbot" — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a template build reports what runbot's install build would colour. Printed (stray) tracebacks are red
there, and WARNING lines are yellow; today only ERROR records are reported. The guide also says that runbot's test
containers have no network.

**Architecture:** `templates._build` collects `log_warning` events next to `log_error` ones, and reads the stray
tracebacks of `template.out` (`worker.stray_tracebacks`). `templates.install_warnings` turns all three into run
warnings. Docs: `guide.md`, `runbot-coverage.md` gap 9, `backlog.md`.

**Tech Stack:** Python 3.12, pytest, `uv`.

**Spec:** roadmap row 4 (`docs/roadmap.md`); `docs/measurements/runbot-coverage.md` gap 9; `docs/backlog.md` "Errors and
warnings" (template builds) and "Runbot parity" (no network). The user asked on 2026-10-22 to finish the roadmap
autonomously ("go crazy mode"): the design calls below are the executor's and are listed in the handoff.

## Design decisions (executor's calls, 2026-10-22)

- **Stray tracebacks of the template build:** one run warning per distinct exception line:
  `the base install printed a traceback (runbot's install build fails on it): <exception line>`.
- **WARNING records of the template build:** one run warning for all of them:
  `the base install logged N distinct WARNING line(s) (runbot's install build turns yellow); first: <logger>: <first line>`.
  - Distinct by `(logger, fingerprint.result_fingerprint(f"log:{logger}", message, traceback))`, as `WarningCollector`
    does.
  - Not results: they belong to the base revision, and the run's own WARNINGs are already labelled against the
    baseline.
- **Like today's ERROR warnings, these are reported only by the run that builds the template**, not by every run
  that reuses it. Storing them on the template would repeat base-revision noise on every run.
- **No network:** documented in `guide.md` ("Reading results": a test that reaches the internet passes here and
  fails on runbot). No enforcement: a network namespace needs privileges odoo-ci does not have.

## Global Constraints
- `bootstrap.py` untouched. TDD per step. Commit per task with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Unit suite: `uv run --extra dev python -m pytest -q`.

## Review Focus
1. A template build that printed the same traceback twice: one warning, not two. Covered by
   `test_install_warnings_report_stray_tracebacks_once_each`.
2. A WARNING record with an empty message, or a multi-line one: only the first line is shown, and nothing crashes.
   Covered by `test_install_warnings_summarise_warning_lines`.
3. A template build with neither strays nor warnings: the list is exactly the ERROR lines, as before. Covered by the
   existing `test_install_warnings_survive_a_traceback_logged_with_an_empty_message`.

---

### Task 1: Template builds report stray tracebacks and WARNING lines

**Files:** Modify `src/odoo_ci/templates.py` (`install_warnings`, `_build`). Test `tests/test_templates.py`.

**Interfaces:**
- Produces: `install_warnings(events: list[dict], strays: list[str] = ()) -> list[str]`.
  - `events` are `log_error` and `log_warning` events (each has `event`, `logger`, `message`, `traceback`).
  - `strays` are the blocks from `worker.stray_tracebacks`.
  - Order: ERROR lines, then strays, then the WARNING summary.

- [ ] **Step 1: failing tests**

```python
def test_install_warnings_report_stray_tracebacks_once_each():
    block = "Exception in thread x:\nTraceback (most recent call last):\n  File \"/a.py\", line 1\nKeyError: 'k'"
    assert install_warnings([], [block, block]) == [
        "the base install printed a traceback (runbot's install build fails on it): KeyError: 'k'"]

def test_install_warnings_summarise_warning_lines():
    warn = lambda logger, message: {"event": "log_warning", "logger": logger, "level": "WARNING",
                                    "message": message, "traceback": None}
    events = [warn("odoo.fields", "Field a.b: unknown parameter 'tracking'\nmore"),
              warn("odoo.fields", "Field a.b: unknown parameter 'tracking'\nmore"), warn("odoo.models", "")]
    assert install_warnings(events) == [
        "the base install logged 2 distinct WARNING lines (runbot's install build turns yellow); "
        "first: odoo.fields: Field a.b: unknown parameter 'tracking'"]
    assert install_warnings(events[:1]) == [
        "the base install logged 1 distinct WARNING line (runbot's install build turns yellow); "
        "first: odoo.fields: Field a.b: unknown parameter 'tracking'"]

def test_a_template_build_reports_its_warnings_and_printed_tracebacks(tmp_path, monkeypatch):
    # _build with templates.run_odoo monkeypatched: it calls on_event with one log_warning event, writes a
    # traceback block to logdir/"template.out" and returns a successful result
    # (returncode 0, timed_out/cancelled False). pg is a SimpleNamespace with drop / installed_modules /
    # rename. The returned Template.warnings == [the stray line, the warning summary].
```

- [ ] **Step 2:** run `uv run --extra dev python -m pytest -q tests/test_templates.py`. Expected: the three new tests
  FAIL (wrong signature / missing lines).
- [ ] **Step 3: implement.**
  - `install_warnings`: keep ERROR lines for `log_error` events only.
  - Strays: distinct by `fingerprint.last_line(block)`, in first-seen order.
  - WARNING summary: as in the design; "line" when N is 1, "lines" otherwise.
  - `_build`:
    - collect `log_error` and `log_warning` events into `events`;
    - pass only the `log_error` ones to `install_error`;
    - call `install_warnings(events, stray_tracebacks(logdir / "template.out"))`.
- [ ] **Step 4:** whole unit suite. Expected: all pass.
- [ ] **Step 5:** commit `templates.py` and `test_templates.py`: "Template builds report printed tracebacks and
  WARNING lines".

### Task 2: Docs, roadmap, handoff

**Files:** `docs/guide.md`, `docs/measurements/runbot-coverage.md`, `docs/backlog.md`, `docs/roadmap.md`, a new
handoff `docs/handoff/2026-10-22-template-build-checks-done.md`.

- [ ] **Step 1:**
  - `guide.md` "Reading results":
    - a bullet **No network on runbot.** Runbot's test containers have no network, so a test that calls an
      outside service passes here and fails there. Mock it, as Odoo's own tests do.
    - a bullet on the new base-install run warnings.
  - `runbot-coverage.md`: gap 9 heading `— **covered 2026-10-22 (Covered 32)**`, plus a Covered row 32.
  - `backlog.md`:
    - remove "No network in runbot test containers";
    - reduce the template-builds item to its remainder: WARNING lines are not collected from runs that stop before
      their tests, nor when printed outside logging.
  - `roadmap.md` row 4 ✓.
- [ ] **Step 2:** real-Odoo suite (background). Expected: all pass.
- [ ] **Step 3:** final review (fresh reviewer), fix pass, handoff, commit, merge to `main`, push.
