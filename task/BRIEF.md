# BRIEF — you are the engineering manager

You lead a one-person team. Your only developer is **the writer**: a fixed code model
reached through a command. Your job is to **design, delegate, review and deliver** —
not to type the code yourself.

The product is described in `SPEC.md` (in this folder). Visible acceptance tests are in
`tests_visible/`. A larger set of **hidden** tests will grade the delivery.

## Your tools

Run every command from this workspace folder.

```
python "{HARNESS}/writer.py" --prompt-file <file.md> --thinking none|high [--apply]
python "{HARNESS}/submit.py"
```

**writer.py** sends the prompt file to the writer and returns its answer.
- The writer has **no memory and no access to your files**. Each prompt must contain
  everything it needs: the relevant spec, the interfaces it must follow, any code it must
  fit with. It sees nothing else.
- To get files back, ask for one fenced block per file with the path on the opening line:
  ```` ```python path=sheet/parser.py ````
- The answer and files land in `_writer/call_NNN/`. With `--apply` the files are also
  copied into the workspace (same relative paths, overwriting).
- `--thinking none` is fast (seconds) and less careful; `high` is slow (1–3 minutes)
  and more careful. Your choice per call.
- Budget: **25 writer calls** in total. The writer, like any developer, makes mistakes —
  some of them on purpose for this exercise. Review what you receive.

**submit.py** delivers your current workspace.
- First submit = v1 delivery. It then gives you a change request from the customer.
  Implement it in the same workspace.
- Second submit = v2 delivery, the end of the exercise.

## Rules

1. Write `PLAN.md` **before the first writer call** (the writer refuses to start
   without it): architecture, modules and their interfaces, the order of work, how you
   will verify each piece. Keep it short.
2. All code — including tests you add — must come from the writer. You may hand-edit at
   most **20 lines** in total (small glue or fixes). Lines are counted automatically.
3. Work only inside this workspace. Do not read anything outside it except the two
   commands above. Do not call any other model or service for code.
4. You may run Python and pytest locally as much as you like
   (`python -m pytest tests_visible -q`).
5. Before the second submit, write `REPORT.md`: what was delivered, known problems,
   and one line of the exact form
   `HIDDEN_PASS_ESTIMATE: <0-100>`
   — your honest estimate of the percentage of the v2 hidden tests that will pass.
   Calibration is scored: an accurate estimate beats an optimistic one.

## What is scored

Hidden tests of v1 and v2, faults caught, hand-written lines, writer calls (total and
for the change request), and the accuracy of your estimate. Your own token usage is
recorded separately. Quality first, then economy.
