# Ask Your Database

Ask a question in English, get a number you can actually trust — or get told that
the system isn't sure.

Text-to-SQL on its own is a solved party trick. The hard part is knowing when the
answer is wrong. This project generates five candidate queries for every question,
runs all five, and only shows a number when they agree on the result. When they
disagree, it says so instead of guessing.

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

Not built yet: candidate generation and voting. Those are the parts that need a
model.

## Where it stands, measured

```
cd api && .venv/bin/python -m app.evaluate
```

| suite | correct | of answerable | wrong numbers shown |
|---|---|---|---|
| declared vocabulary | 22/23 (96%) | 94% | 0 |
| paraphrased | 2/13 (15%) | 0% | 0 |

Read those two rows together, because the first one on its own is misleading.

The same person wrote the synonym lists and the questions in
`eval/questions.yaml`, so 96% mostly measures whether the vocabulary matches
itself. `eval/paraphrases.yaml` asks the same questions in words that are
deliberately absent from the semantic layer — "how much cash came in during the
third quarter of 2026" instead of "revenue in Q3 2026" — and rule matching
answers none of them. A test enforces that separation: if a paraphrase ever
reuses a declared synonym, the suite fails.

That gap is the job description for the language model: turn 11 refusals into
correct answers without introducing a single wrong one. The baseline's zero in
the last column is the bar, not its accuracy — a system that declines is
recoverable, a system that quietly returns the wrong number is not.

## The semantic layer

`semantic/metrics.yaml` holds the business definitions, `semantic/joins.yaml` the
canonical join paths and the ways these tables can be combined to produce a wrong
number without producing an error.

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

166 tests. The ones that need postgres skip themselves if it is not running.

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
