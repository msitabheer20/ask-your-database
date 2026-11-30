# Ask Your Database

[![tests](https://github.com/msitabheer20/ask-your-database/actions/workflows/tests.yml/badge.svg)](https://github.com/msitabheer20/ask-your-database/actions/workflows/tests.yml)

Ask a question in English, get a number you can actually trust — or get told that
the system isn't sure.

Text-to-SQL on its own is a solved party trick. The hard part is knowing when the
answer is wrong. This project generates five candidate queries for every question,
runs all five, and only shows a number when they agree on the result. When they
disagree, it says so instead of guessing.

![A verified answer: 7,476,107.79, five of five candidates agreeing from three
genuinely different queries, and the SQL that ran](docs/verified-answer.jpg)

Every answer carries its own evidence. And a question with no single right
answer is sent back with the measures it could have meant, rather than answered
by whichever one the model reached for first:

![A refusal: who is our best customer, ranked by which measure, offering
revenue, booked value, orders and average order value](docs/refusal.jpg)

## Status

Early, but the parts that do not need a language model are done and tested.

| Working | Where |
|---|---|
| Demo warehouse, deterministic seed | `db/init/` |
| Read-only role, 8s statement timeout | `db/init/03_readonly_role.sql` |
| SQL guard rails on the parse tree | `api/app/guard.py` |
| Plan-cost ceiling before execution | `api/app/execute.py` |
| Result fingerprinting for agreement | `api/app/fingerprint.py` |
| Schema introspection with value lists | `api/app/introspect.py` |
| Semantic layer, validated against the live schema | `semantic/`, `api/app/semantic.py` |
| Deterministic SQL compiler (the eval baseline) | `api/app/compile.py` |
| Rule based question parsing (zero tokens) | `api/app/parse.py` |
| Eval harness, gold set, paraphrase set | `eval/`, `api/app/evaluate.py` |
| Verification layer: clustering, confidence, refusal | `api/app/vote.py` |
| Candidate drafting, OpenAI or Gemini, no SDK | `api/app/generate.py` |
| Declared hazards enforced on generated SQL | `api/app/hazard.py` |
| Vague rankings sent back for clarification | `api/app/clarify.py` |
| Typed refusal codes, so refusals can be counted | `api/app/vote.py` |
| `POST /ask`, with the full audit trail in the response | `api/app/main.py` |
| A page that renders that trail, refusals included | `web/` |
| Tests for the page, including what it must never show | `web/src/*.test.*` |

284 python tests and 23 on the page, run on every push against a real postgres.
The only part that cannot be unit tested is the model itself, so everything
around it is: candidates are scripted in the tests, which makes them about the
machinery rather than about whether a model had a good day.

Drafting runs against OpenAI by default. The Gemini path (`DRAFTER=gemini`)
is written and tested against a stubbed transport, but it has not been run
against the live API, so treat it as unverified.

## Where it stands, measured

```
cd api && .venv/bin/python -m app.evaluate --model
```

| system | declared vocabulary | paraphrased | wrong numbers |
|---|---|---|---|
| rules + compiler, no model | 22/23 (96%) | 2/13 (15%) | 0 |
| drafted, guarded, voted, hazard-checked | 23/23 (100%) | 12/13 (92%) | 1 (in the paraphrase suite) |
| the same, plus the clarity check | **23/23 (100%)** | **13/13 (100%)** | **0** |

Drafting with `gpt-5.4-mini` is what turns 11 refusals into answers: the rules
baseline cannot answer "how much cash came in during the third quarter of 2026"
because "cash" is not in its vocabulary, and no amount of YAML fixes that
without eventually listing every word in English. Median 1.7s per question
against 1ms for the baseline, which is the honest cost.

Both suites are run on every change because the first column alone is
misleading. The same person wrote the synonym lists and the questions in
`eval/questions.yaml`, so 96% there mostly measures whether the vocabulary
matches itself. `eval/paraphrases.yaml` deliberately avoids every declared
synonym, and a test fails the build if a paraphrase ever reuses one.

Because candidates are sampled at temperature 0.8, these numbers move by a
question or two between runs. Both suites are clean as of the last run, but
that is a snapshot and not a guarantee; the three rows above were measured
within an hour of each other, on the same data, with the same model.

### What the measurement actually found

The first run with a live model scored 22/23 and 11/13 but produced three wrong
answers, and all three were marked `verified` with confidence between 0.80 and
1.00, each from three genuinely different queries. One of them was
`revenue by product category`: every candidate reached for the same fan-out
join, so they agreed on a number roughly three times too large.

That is the limit of self-consistency, and it is not a tuning problem.
Agreement detects mistakes candidates make *independently*. A model has
systematic biases, so its candidates make some mistakes *together*, and no
number of votes will see them.

The fix was to stop treating the declared hazards as advice in the prompt and
enforce them on the SQL instead (`api/app/hazard.py`). That check is
scope-aware: the declared fix for the fan-out hazard is to aggregate one side
in a subquery first, and such a query still mentions both tables, so only
tables joined inside the *same* query scope are refused. Enforcing it took the
declared suite from 22/23 with one wrong answer to 23/23 with none.

The eval also caught a bug in the eval. p08 was "which salespeople brought in
the most money?", inheriting its gold SQL from "revenue by sales rep" — but one
asks for a top-N and the other is a full breakdown, so the system was being
marked wrong for answering the question as asked.

### Candidates were being thrown away

Tracing a refusal of "how many active customers do we have?" showed all five
candidates rejected with `schema public is not readable`. The model writes
`public.customers`, because that is Postgres' default schema and habit is
strong. One or two candidates per question were dying this way, which is also
where most of the run-to-run variance came from: when enough of them die, a
clear question gets refused.

The guard already repairs a *missing* schema by qualifying bare table names, so
it now repairs a *wrong* one the same way, for known tables only. It can only
ever repoint a table at the single readable schema, so it cannot widen what a
query reaches, and `public.pg_shadow` is still refused because that table does
not exist in the catalog. Fixing this removed every spurious refusal: declined
answerable questions went from 3 and 5 to zero in both suites.

### What did not work: asking the model whether it is sure

The obvious fix for the superlative questions is to ask the model which metric
a question means before drafting, and refuse when it names more than one. It
was built, measured, and removed, because it made the system worse:

| | declared | paraphrased |
|---|---|---|
| with the probe | 22/23, 1 wrong | 11/13, 2 wrong |
| without it | 23/23, 0 wrong | 12/13, 1 wrong |

It also failed at the one job it was added for. Asked in isolation what "name
our most valuable buyer" means, it answers `booked_value` — one metric,
confidently — so it never fires on the question that motivated it. A model
eager to resolve ambiguity is a bad ambiguity detector, and that eagerness is
the same bias that makes voting miss shared mistakes. Asking a biased judge
whether it is biased does not work; the hazard check works because it does not
ask.

### What did work: declaring the ambiguity instead

The questions the probe was supposed to catch are now refused before a model is
asked at all. `semantic/metrics.yaml` declares the words that rank or judge
without saying by what — `best`, `worst`, `most valuable`, `performance` — and
`api/app/clarify.py` refuses any question that uses one of them and names no
metric anywhere:

```
'best' ranked by which measure? name one of: revenue, booked value, orders,
average order value
```

Naming the measure disarms it, which is the property that makes the check
usable: "which region had the highest revenue?" goes straight through, because
it says what it wants. Every answerable question in both suites passes
untouched, and the response carries the term and the measures on offer as
structured fields, so a client can show them as buttons rather than prose.

| | declared | paraphrased |
|---|---|---|
| clarity check off | 23/23, 1 wrong | 12/13, 1 wrong |
| clarity check on | 23/23, 0 wrong | 13/13, 0 wrong |

The declaration has to stay honest, so the semantic layer refuses to load if a
word is declared ambiguous *and* listed as a metric synonym: the same word
cannot both name a measure and fail to name one, and without that check
whichever test ran first would silently win.

This is the third time in this project that a deterministic layer has beaten
a model asked to judge its own work — guard, hazards, and now this. The
pattern is not that models are bad at reasoning; it is that a model asked
whether its own answer is trustworthy brings the same biases to the second
question as the first.

## The verification layer

`api/app/vote.py` is the part that earns the trust. Five candidates are drafted
independently, each one is guarded, run under the read-only role, and reduced to
a fingerprint of its result set. Candidates are then grouped by that fingerprint
and the biggest group wins, if it wins by enough.

```
5 candidates drafted, 5 ran, 5 genuinely different queries.
-> 3 agreed on 2616957bdf83042c (1 row(s): 91650755.41)
   2 agreed on 03269140ff9bfb9e (1 row(s): 276573284.38)
answered, confidence 60%
```

Those two numbers are the fan-out trap from the section above, caught in the act.
The three that agree join `payments` to `orders`; the two that lose join through
`order_items` as well and count every payment once per line on its order. Both
run without error. Only one is right.

Counting votes is the easy part. Three things make it harder, and all three are
in the policy rather than left as an afterthought:

- **Agreement between identical queries is not evidence.** Five copies of one
  query agree perfectly and prove nothing, so diversity is measured separately
  from agreement and unanimity among clones is refused outright.
- **An empty result set is a magnet.** A typo in a filter, the wrong date range
  and an inner join that matches nothing all return zero rows, so wrong queries
  agree on "nothing" far more easily than they agree on a number. An empty
  winner has to be unanimous.
- **A tie is never an answer**, however the threshold is set.

What voting cannot do is notice a mistake every candidate makes. That was
asserted as a test before there was a model to try it on
(`test_a_wrong_majority_is_answered_and_that_is_the_known_limit`) and then
happened for real on the first live eval run, which is what
`api/app/hazard.py` exists to catch. Agreement is one layer of defence, not the
whole of it:

| layer | catches | misses |
|---|---|---|
| guard (`guard.py`) | anything that is not a plain SELECT | wrong but valid SQL |
| clarity (`clarify.py`) | questions with no single right answer | vagueness nobody declared |
| voting (`vote.py`) | mistakes candidates make independently | mistakes they all make |
| hazards (`hazard.py`) | the specific traps declared in YAML | traps nobody declared |

Only one of those four looks at the model's output. The other three are
deterministic, and they are the ones that moved the numbers.

## Asking a question

```
cd api && .venv/bin/uvicorn app.main:app --reload
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "how much revenue did we make in Q3 2026?"}' | jq
```

A refusal is a `200` with `answered: false` and a reason, not an error: being
unsure is a normal outcome here. Either way the response carries how many
candidates ran, how many were genuinely different queries, the SQL that was
executed, and the rival answers that lost — enough for someone to check the
number instead of taking it on faith.

Drafting needs `OPENAI_API_KEY` in `.env`, or `GOOGLE_API_KEY` with
`DRAFTER=gemini`. To check a Gemini key and see which model names it actually
accepts:

```
cd api && .venv/bin/python -m app.generate
```

## The page

```
cd web && npm install && npm run dev
cd web && npm test
```

React and Vite, no UI framework, about 300 lines. It needs the API on :8000 and
proxies to it, so the browser only ever talks to one origin and the backend
needs no CORS middleware — one less thing configured permissively in a project
about not trusting things.

The page exists because the interesting part of an answer is everything around
the number. Every result shows how many of the candidates agreed and how many
were genuinely different queries, the SQL that actually ran, the rival answers
that lost with their own SQL, and any candidate the guard or the hazard check
threw out. A refusal is rendered as a first-class result rather than an error
state: the fan-out refusal shows the hazard in full, and a vague question shows
its measures as buttons, where clicking one re-asks the question with that
measure named — which is exactly what disarms the check.

The tests are mostly about what the page must *never* do, because this is the
layer where a trustworthy backend can still produce an untrustworthy screen: a
figure rendered without its agreement, a refusal styled as an answer, or a
stale number left up after a failed request. None of those would fail a single
backend test, and all three are quiet lies. Each one has a test that was
checked by breaking the code and watching it fail.

## The semantic layer

`semantic/metrics.yaml` holds the business definitions and the words that are
too vague to answer, `semantic/joins.yaml` the canonical join paths and the ways
these tables can be combined to produce a wrong number without producing an
error.

```
cd api && .venv/bin/python -m app.semantic
```

That prints the definitions as the model will see them and checks every table and
column against the live database, so a typo in the YAML fails loudly.

The compiler in `api/app/compile.py` turns a request like
`revenue by region since July` into SQL with no model involved. It refuses one
thing on purpose: asking for revenue broken down by product category would need
`payments` joined to `order_items`, which multiplies every payment by the number
of lines on its order. It raises and names the fix instead of returning a number
that is quietly 3x too big.

## Backend

```
python3 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements-dev.txt
cd api && .venv/bin/python -m pytest
```

270 tests. The ones that need postgres skip themselves if it is not running,
which is convenient locally and dangerous in CI, so
`.github/workflows/tests.yml` fails the build if anything skipped: a green tick
over a suite that never reached the database is worth less than a red one.

The eval is deliberately not in CI. It calls a paid API and its numbers move
between runs, so it is something to read, not a gate.

## Running the database

```
docker compose up -d
psql postgresql://ayd:ayd@localhost:5455/ayd
```

Port 5455 on the host — 5432, 5433 and 5434 are already in use here. Bound to
localhost only.

Two roles exist. `ayd` owns the schema; `ayd_ro` is what the app will connect as —
read-only at the role level with an 8 second statement timeout, so a generated
`UPDATE` fails in the database and not just in application code.

## The data

A small sales warehouse: 6 regions, 500 customers, 120 products, 24 reps,
20,000 orders, ~50,000 order lines, plus payments and refunds.

It is deliberately not clean, because clean data hides the whole problem:

- **"Revenue" has at least three defensible definitions.** Sum of
  `quantity * unit_price` off the order lines, sum of `payments.gross_amount`, or
  sum of `payments.net_amount` after processor fees. They give different numbers.
- **Orders have two dates.** `placed_at` and `shipped_at`. "Sales in October"
  depends on which one you mean.
- **Some orders must be excluded.** `status` can be `void`, and `refunded` orders
  have a matching row in `refunds` that may be partial.
- **Discounts live on the line, not the order.** Forgetting `discount_pct`
  overstates everything by a few percent — small enough that nobody notices.

Every one of those is a trap a language model falls into, and the point of the
semantic layer is to settle them once in YAML instead of per question.

## Licence

MIT.
