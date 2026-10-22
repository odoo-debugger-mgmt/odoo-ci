# Handoff — 2026-10-22: template build checks, "no network on runbot" (roadmap row 4)

## State
- **Merged to `main` and pushed.** Plan `docs/superpowers/plans/2026-10-22-template-build-checks.md`, executed
  inline, plus one final-review fix. Roadmap row 4 is ticked; gap 9 is covered (Covered 32).
- The user asked on 2026-10-22 to finish the roadmap autonomously. Their decisions for the remaining rows are in
  `docs/roadmap.md` ("Decisions taken on 2026-10-22").
- **`templates.install_warnings(events, strays)`:** the run that builds a template gets run warnings for:
  - the build's ERROR records (as before);
  - its printed tracebacks (`template.out`, one line per distinct exception line);
  - its WARNING records, summed up in one line: "N distinct WARNING lines …; first: …".

  Runbot checks tracebacks only in a build no WARNING made yellow. So when the build logged WARNINGs, the
  traceback lines (printed, or logged below ERROR) say "runbot's install build shows it only as yellow".
- **Guide:**
  - the base-install warnings (under "Warnings");
  - a new bullet, "No network on runbot": mock outside calls.
- **Calls made** (executor's, not discussed):
  - these are run warnings, not results;
  - only the run that builds the template reports them, as for the ERROR lines before;
  - no network enforcement.
- **Tests:**
  - unit: 457 passed, 28 skipped;
  - real-Odoo suite (18.0): 484 passed in 20 min (on dbf671f; the review fix after it only changes warning wording, which no real-Odoo test asserts).
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 1 Important (fixed: the "red" wording was wrong in
  builds with WARNINGs, which is nearly every template build; the user's builds log 2–3 distinct ones), 5 Minor.
  - Deferred minors:
    - strays are grouped by their raw exception line, not by fingerprint, so addresses and paths split them;
    - the WARNING summary does not say "base branch, not yours" in the line itself;
    - gap 9's body in `runbot-coverage.md` still reads as before (bodies are kept as a historical record);
    - a failed template build whose cause was a printed traceback says "no error was logged".

## Next
Roadmap rows 5–6: `--full` from a fresh install of the head tree. The plan is already written:
`docs/superpowers/plans/2026-10-22-full-from-head-template.md`.
