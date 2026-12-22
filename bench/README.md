# Does an inspector keep wrong code out?

A coding agent can pass your tests and still be wrong, because no project tests everything. This benchmark counts how often such a
change gets merged, without and with an inspector.

The run has not been made yet.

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

What came before the plan: a trial with programming puzzles (LiveCodeBench) was dropped, because most scored mistakes there turned
out to be second correct answers, and on the puzzles with a single answer the builder made no mistake alone. In the trial with 6
SymPy issues, 2 first versions were wrong and the inspector approved both.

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
