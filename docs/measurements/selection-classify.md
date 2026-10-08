# Classified model changes: measurements (2026-10-08)

Plan: `docs/superpowers/plans/2026-10-08-odoo-ci-classify-model-changes.md`. A changed statement
of a model class now counts for rule (b) only when it overrides a name another module, a mixin or
the ORM declares (or the ORM runs it); own fields and methods are *additive*; rule (f) adds
`base`'s every-model checks to any model change. Sources: today's odoo/enterprise 18.0 checkouts.
Scratch outputs: `~/Dev/odoo-ci-phase3/classify-*.{txt,tsv,log}`.

## Step 0 PRs
`scripts/replay_selection.py` on the Phase 3 scratch clones, same heads and bases as
`phase3.md` ("Replay of the Step 0 PRs").

| PR | expected tests (Step 0) | hit? | classes Phase 3 → now | coverage |
|---|---|---|---|---|
| aimshee#28 | `/base:TestInvisibleField` | HIT (rule d) | 275 → 253 /542 | 50.7% → 46.7% |
| sharjah#115 | `/planning:TestUserAccess`, `/web:MobileWebSuite`, `/sharjah_employee_update` | HIT ×3 | 33 → 35 /699 | 4.7% → 5.0% |
| sharjah#116 | `/hr_appraisal:TestHrAppraisalRequestUi` | HIT | 138 → 140 /778 | 17.7% → 18.0% |
| alan#44 | install failure | not replayed: it fails at scope resolution, before selection, which this plan does not touch | — | — |

**Hit rate: 5/5**, unchanged. After the final review's fixes (see the last section) the hit rate and
the class counts are the same; only sharjah#115's `additive:` line goes (its changed field is read
by client code). The `additive:` lines the script printed before those fixes:
- aimshee#28: `account.move.line` (`_inherit` + 1 more), `res.company` (`_inherit` + 2 more).
- sharjah#115: `hr.employee.update` (own field `certificate`).
- sharjah#116: none.

The +2 on the sharjah PRs is rule (f). What still selects aimshee#28's 253 classes: `account.move`
touched by the XML view `view_move_form` (rule b, 165 classes), `sale.order` by `view_order_form`
(26), a stored computed field on `account.move` (rule c, 20). sharjah#116's 85 `res.company`
classes come from an `@api.constrains` method (the ORM runs it on every company create).

## Merged PRs
`scripts/replay_prs.py` over the same 20 + 32 merged PRs as the 2026-10-08 wider replay
(`phase3.md`, "Wider replay"); the same PRs fail for the same reason (merge commit gone: aimshee
26; sharjah 53, 55, 57, 58, 65, 74, 78, 80, 84, 88, 89, 105–107). "Before" = Phase 3's change
analysis with today's selector, so it includes rule (f). Check: on every PR, before = the
2026-10-08 run's selection + the PR's rule (f) classes.

| repo | | 2026-10-08 (no rule f) | before (Phase 3 + f) | after (plan) | after (+ review fixes) |
|---|---|---|---|---|---|
| aimshee (20) | median coverage | 4.2% | 4.7% | 4.4% | 4.4% |
| | PRs > 30% | 8 | 8 | 7 | 7 |
| | PRs > 20% | 8 | 8 | 8 | 8 |
| | PRs < 5% | 10 | 10 | 10 | 10 |
| | classes selected | 2110 | 2142 | 1956 | 2040 |
| | per rule a / b / c / d / e / f | 111 / 1867 / 119 / 13 / 0 / – | | 111 / 1715 / 84 / 14 / 0 / 32 | 111 / 1805 / 79 / 13 / 0 / 32 |
| sharjah (32) | median coverage | 7.5% | 7.8% | 6.8% | 6.8% |
| | PRs > 30% | 1 | 1 | 1 | 1 |
| | PRs > 20% | 3 | 4 | 2 | 2 |
| | PRs < 5% | 10 | 10 | 11 | 11 |
| | classes selected | 2296 | 2358 | 1995 | 2037 |
| | per rule a / b / c / d / e / f | 78 / 1999 / 169 / 25 / 25 / – | | 78 / 1633 / 171 / 25 / 26 / 62 | 78 / 1687 / 159 / 25 / 26 / 62 |

Classes are counted by each spec's first reason. With the plan's rules, rule (b)'s share drops from
88.5% to 87.7% (aimshee) and from 87.1% to 81.9% (sharjah); with the review fixes, to 88.5% and
82.8%. Net, against "before": aimshee −5% of selected classes, sharjah −14%. Biggest drops: sharjah #77 156 → 63, aimshee #6
265 → 181, sharjah #86 154 → 84, #64 73 → 19, #73 132 → 80, #52 92 → 42. One PR grows:
sharjah #66 83 → 96, because new stored computed fields on `hr.employee`, `hr.attendance` and
`planning.slot` are now high-impact (rule c).

What still triggers rule (b) after the change, in classes (scratch script, without the base scope,
so totals differ slightly from the table):

| trigger | aimshee | sharjah |
|---|---|---|
| an XML view of the model (`<field name="model">`) | 1017 | 229 |
| override of another module's / a mixin's / the ORM's name | 274 | 628 |
| own method used by other client Python | – | 286 |
| non-stored compute | 348 | 106 |
| `@api.constrains/onchange/ondelete` | – | 153 |
| other class attribute (`_order`, `_rec_names_search`, `_sql_constraints`, …) | – | 136 |
| "class header" fallback (see Findings) | 36 | 66 |
| field redefined | 31 | 1 |

## What became additive
Diffs read for the five biggest drops (plus aimshee #1 and #21):
- **aimshee #6** (−84): `account.move` own field `payment_line_ids` and own method
  `_get_payment_lines_in_groups()`; `res.partner` own method `_get_full_address_string()`;
  `product.stone.type` own field `is_diamond`. Both methods are called only from the client's own
  QWeb reports (`aimshee_gold_lot_costing/reports/custom_report_invoice.xml`,
  `custom_report_sale.xml`, new `ir.actions.report` on `account.move` and `sale.order`).
  **Looks wrong for one standard test:** `base:TestReports.test_reports` renders every generic
  QWeb report, client reports included, for up to 10 records, so it runs these helpers. Phase 3
  did not select it either (`base` does not extend `account.move`), so this is a gap, not a
  regression. (After the review both helpers count as used: QWeb expressions are references.)
- **sharjah #77** (−93): own fields on standard models, own helpers of `hr.effective.attendance`
  that the PR removes (`_get_calendar_work_hours()`, …; nothing at the head references them), and
  `hr.attendance._cron_auto_check_out_planning_employees()`, called only from an `ir.cron` record
  (`data/ir_cron.xml`). Correct: no standard flow reaches them.
- **sharjah #86** (−70): `hr.employee` own field `movement_id` and button method
  `action_view_movement()`, own fields on `res.company`/`res.config.settings`, the new model
  `hr.employee.movement`. Correct for `res.company`. For `res.config.settings` see Findings: the
  model stays touched here only because the PR also changes the settings view.
- **sharjah #64** (−54) and **#73** (−52): new models (`ramadan.working.hours`, `.line`,
  `attendance.weekdays`) and own fields on `res.company`, `res.config.settings`,
  `resource.calendar(.attendance)`. Correct. The class names are the client's own
  (`ResourceCalendar` with `_inherit = 'resource.calendar.attendance'`).
- aimshee #1 (−35) and #21 (−38): own fields and button methods on `account.move`/`res.company`;
  #21's drop is its non-stored compute on `res.partner` no longer being high-impact (rule c
  38 → 0 classes); it stays in rule (b), which already selected the rest, as planned.

No `_inherits` delegation, server action or `t-call` of a model method other than the reports
above showed up in these diffs.

## After the final review (2026-10-08)
The whole-branch review found false-negative paths the plan's classification opened; the fixes
(each with a failing test first):
- a class whose `_name`/`_inherit` changes counts as changed in full, for its old and new models;
- an existing own field that is changed or removed while client code reads it touches its model;
- names in client QWeb `t-*` expressions count as "used by other client code" (a helper called from
  an inherited standard report template runs in standard report tests);
- a compute of a redefined field whose declaration does not say `store` is high-impact (the field
  may be stored by its first definition);
- Odoo 19's annotated field declarations (`x: Model = fields.X(...)`) are indexed;
- any `res.config.settings` change selects `base:TestResConfigExecute` (Finding 2).

Their cost on the 52 PRs: two PRs grow. aimshee #6 goes back to 265 classes: its two helpers are
called from the client's own QWeb reports, which the QWeb rule cannot tell from inherited standard
ones. sharjah #77 goes from 63 to 105: `hr.employee.effective_planning_slot_ids` and three other
existing own fields change while client code reads them.

## Findings
1. **Classification shrinks rule (b) by 8% (aimshee) and 18% (sharjah), not by most of it.** The
   premise, that rule (b) is mostly additive changes, holds for sharjah's biggest PRs but not
   overall: on aimshee, XML views are the largest trigger (1017 classes): a form-view extension
   "touches" its model, and `account.move` alone has ~170 classes. The next lever is the view
   rule. A view extension can break standard tests that open the model's form (`Form(...)`), so
   narrow it to those classes rather than every class mentioning the model.
2. **(Fixed after the review.) Own fields on `res.config.settings` are not reachable only by the client.**
   `base:TestResConfigExecute` creates and `execute()`s every settings model, which processes every
   field generically (`config_parameter`, `group_*`, `module_*`, related). Phase 3's rule (b)
   selected it (it mentions `res.config.settings`, which `base` defines). In all 52 PRs the same
   PR also changed a settings view, so it stayed selected; a PR adding only a settings field would
   now lose it.
3. **Helpers called only from QWeb reports were additive** (aimshee #6). After the review, names in
   client QWeb expressions count as used, so they touch their model again. `base:TestReports`,
   which renders every generic report, client reports included, is still never selected: it was
   not in Phase 3 either, and selecting it for report changes is in the backlog.
4. **The "class header" fallback fires on whitespace.** A changed line inside a class that
   belongs to no statement (a blank line with trailing spaces, a comment) touches the model.
   aimshee #5: three whitespace-only lines in `ProductProduct` select 36 `product.product`
   classes for nothing. The plan's table meant a change of the class header itself.
5. Stored computed fields as high-impact grow one PR (sharjah #66, +13): the intended trade.
