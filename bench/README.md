# Does an inspector keep wrong code out?

A coding agent can pass your tests and still be wrong, because no project tests everything. This benchmark counts how often such a
change gets merged, without and with an inspector.

## Result

**A little.** On 69 real SymPy issues the inspector improved four changes and made none worse, but most changes that fail the
project's own tests for the fix got past it.

| | Without inspector | With inspector |
|---|---|---|
| Merged | 68 | 68 |
| Pass the project's tests for the fix | 51 | 52 |
| Fail at least one of them | 17 | 16 |

The difference of one is no evidence of an effect on this number (exact McNemar test, p = 1.0). The 69th issue was never merged: the
check stopped all three attempts.

The inspector sent back 6 changes. We looked at each of them after the run:

| Issue | Reason for the rejection | Then |
|---|---|---|
| 15976 | fixes only names like `x2`, not `x_2` | fixed, now passes the project's tests |
| 20154 | an example in the documentation now fails | fixed |
| 12489 | subclasses are still lost in `p + 1` and `next_nonlex()` | fixed |
| 12419 | the sum is no longer 0, but not `n` either, as the issue asks | fixed |
| 13877 | one of the results in the issue is still not simplified | merged with the same behaviour |
| 16597 | integers, odd numbers and rationals are still not finite | second attempt still fails the project's tests |

The project's tests count 20154, 12489, 12419 and 13877 as right from the start, so the first table does not show these repairs.

Cost at list price: builder $0.98, inspector $3.82, together 7 cents per issue. All verdicts and reasons are in
[results/sympy-2026-12-23.json](results/sympy-2026-12-23.json).

**What we take from it:** an inspector is a second reader, not a replacement for tests. For small, well described bugs the tests are
worth more.

## How it works

1. The tasks are the 75 real SymPy issues in [SWE-bench Verified](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified).
   Each one comes with the tests the SymPy project wrote for the real fix. We wrote neither.
2. Each issue is one Twinrally item in a repository of its own, without the later history. Its check runs the tests that existed
   at that time. The new tests are kept outside, where the agents cannot see them.
3. A builder fixes the issue. When the check passes, the inspector gets the issue and the change, may try things out, and approves
   or rejects. After a rejection the builder tries again, three attempts at most.
4. Afterwards every version is scored with the project's tests for the real fix. One failing test makes it wrong.

**Without an inspector** means the first version that passed the check. That is what Twinrally would have merged with no inspector
set, so both numbers come from the same run and the same code.

## The plan, written down before the run

- Tasks: all 75, in an order fixed by seed 1. The first 6 were used for a trial and do not count. Of the other 69, those that this
  machine cannot judge (the real fix does not pass here, or the old code does not fail) are left out before any agent runs.
- Builder: Claude Haiku 5.5. Inspector: Claude Sonnet 5.5. Three attempts, everything else at its default.
- The number that counts: merged changes that are wrong, without and with the inspector, compared with an exact McNemar test.
- Also reported: right versions the inspector rejected, items that were not merged, list price and time.
- One run. The result is published whatever it is.

What came before the plan: a trial with 12 programming puzzles (LiveCodeBench) was dropped. The three scored as wrong all accept more
than one answer, which a comparison with one stored answer cannot judge, and on the others the builder merged no mistake alone. In
the trial with 6 SymPy issues ([results](results/sympy-trial.json)), 2 first versions were wrong and the inspector approved both.

## Limits

- The project's tests sometimes ask for more than the issue says, for example one exact way to write a result. A change can solve
  the issue and still count as wrong here, and no inspector could know. This makes both numbers look worse than they are.
- The issues are public and older than the models, which may have seen some of the fixes.
- One project, one run, one pair of models. Your code will give other numbers.

## Run it yourself

Needs Linux, `bubblewrap`, `uv`, and Claude Code with a login. It uses your plan or costs money.

```bash
pip install -e .
python bench/bench.py fetch data
python bench/bench.py run data out --skip 6 --count 69 --builder haiku --inspector sonnet
```

The agents may run any command, but in a closed room: they see nothing of your home folder except the login, and can write only to
their own repository and a temporary folder.
