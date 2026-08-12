# AI Usage

**Tool used:** Claude (Anthropic), via chat.

## How it was used

I shared the assessment's `PROBLEM_STATEMENT.md` and the starter code
(`app.py`, `fulfilment/__init__.py`, `fulfilment/db.py`, `fulfilment/orders.py`,
`schema.sql`, `seed.sql`, `conftest.py`, `test_smoke.py`) and asked for a
defect analysis against the spec, followed by corrected code and an
expanded Pytest suite.

Representative prompts:
- "Here's the problem statement and starter code — what are the defects
  against the spec, organized by the evaluation categories?"
- "Fix the atomicity, validation, transition, idempotency, and reporting
  issues you found, and write tests proving each fix."

## How the output was verified

- Read through every defect explanation against the specific requirement
  in `PROBLEM_STATEMENT.md` it corresponds to, to confirm the diagnosis
  was actually correct and not just plausible-sounding.
- Ran the full test suite (`pytest -v` / an offline fixture-equivalent
  runner) and confirmed all tests pass against the fixed code.
- Manually traced through the atomicity fix in `create_order` and
  `add_event` — checked that writes only happen after all validation, and
  that a single `commit()`/`rollback()` pair wraps each operation.
- Manually re-derived the report query logic (why the original 3-way join
  caused fan-out double counting, and why splitting into three independent
  queries avoids it) rather than accepting the fix without understanding
  the SQL behavior.
- Cross-checked the status transition map (`ALLOWED_TRANSITIONS`) line by
  line against the spec's required flow and cancellation rules.

## What I did not do

- I did not accept any suggestion without reading and understanding it —
  I can walk through the reasoning for every fix in `DEFECT_REPORT.md` and
  the corresponding code changes during the live review.