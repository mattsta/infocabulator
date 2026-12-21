# Plans

How work is planned and tracked as the system grows.

| Document                    | Holds                                                             | Changes when                                         |
| --------------------------- | ----------------------------------------------------------------- | ---------------------------------------------------- |
| `docs/roadmap.md`           | The index: every milestone, one-line status, high-level checklist | a milestone starts, finishes, or changes scope       |
| `docs/plans/M<n>-<name>.md` | The detailed, iterative plan for one milestone                    | before each iteration starts and after it's verified |
| `docs/decisions/` (ADRs)    | _Why_ — decisions that constrain future work                      | a significant choice is made or reversed             |
| `docs/runbook.md`           | How to run and use what exists                                    | a user-visible behaviour ships                       |

## A milestone plan has

1. **Goal** — the user-visible outcome, one paragraph.
2. **Non-goals** — what this milestone deliberately doesn't do.
3. **Design** — data flow, data model, interfaces; links to ADRs.
4. **Iterations** — small, shippable steps, each with:
   - _Goal_, _Tasks_ (checklist), _Acceptance_ (testable statements),
     _Verification_ (how it was checked, with dates), _Notes_ (what we learned).
5. **Risks & open questions** — each with an owner or a decision point.
6. **Change log** — dated one-liners when the plan changes.

## Iteration status

`planned` → `in progress` → `verified (automated)` → `verified (real browser)` → `done`

- _Verified (automated)_: tests + lint green, plus an end-to-end run against a real
  server with a simulated browser.
- _Verified (real browser)_: driven in real Firefox/Chrome (headless DevTools protocol)
  or confirmed by the user in their own session.
- An iteration is only `done` when its acceptance statements are all met.

## Rules

- Update the plan in the same commit as the work.
- New scope goes into a later iteration or the milestone's _Backlog_, never silently
  into the current one.
- If a finding changes the design, write it in _Notes_ and, if it constrains future
  work, an ADR.
