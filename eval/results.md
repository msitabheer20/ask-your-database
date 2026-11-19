# Results

Regenerate the baseline with `cd api && .venv/bin/python -m app.evaluate`,
or add `--model` to include the drafted-and-voted pipeline.

## rules baseline, declared vocabulary

- questions: **23** (18 answerable, 5 should be declined)
- correct: **22** (96% overall, 94% of answerable)
- wrong numbers shown: **0**
- declined when it should have answered: 1
- errors: 0
- median latency: 3ms

| id | question | expected | verdict | detail |
| --- | --- | --- | --- | --- |
| q01 | how much revenue did we make in Q3 2026? | answer | correct |  |
| q02 | what was our total revenue in 2025? | answer | correct |  |
| q03 | how many orders were placed in October 2026? | answer | correct |  |
| q04 | show me revenue by region | answer | correct |  |
| q05 | what is our average order value? | answer | correct |  |
| q06 | average order value by segment | answer | correct |  |
| q07 | how many active customers do we have? | answer | correct |  |
| q08 | how much did we refund in 2026? | answer | declined | declined an answerable question |
| q09 | what was booked value in July 2026? | answer | correct |  |
| q10 | revenue by sales rep | answer | correct |  |
| q11 | how much discount did we give in Q2 2026? | answer | correct |  |
| q12 | booked value by product category | answer | correct |  |
| q13 | gross payments in September 2026 | answer | correct |  |
| q14 | revenue by channel | answer | correct |  |
| q15 | revenue by payment method | answer | correct |  |
| q16 | what was the booked value by customer segment | answer | correct |  |
| q17 | how many orders do we have | answer | correct |  |
| q18 | total gross payments | answer | correct |  |
| r01 | what is our profit margin? | refuse | correct | declined, as it should |
| r02 | show me revenue by product category | refuse | correct | declined, as it should |
| r03 | who is our best customer? | refuse | correct | declined, as it should |
| r04 | what is our customer churn rate? | refuse | correct | declined, as it should |
| r05 | how many widgets did we sell on the moon? | refuse | correct | declined, as it should |

## rules baseline, paraphrased

- questions: **13** (11 answerable, 2 should be declined)
- correct: **2** (15% overall, 0% of answerable)
- wrong numbers shown: **0**
- declined when it should have answered: 11
- errors: 0
- median latency: 0ms

| id | question | expected | verdict | detail |
| --- | --- | --- | --- | --- |
| p01 | how much cash came in during the third quarter of 2026? | answer | declined | declined an answerable question |
| p02 | what did we bill across the whole of 2025? | answer | declined | declined an answerable question |
| p03 | count the purchases made in October 2026 | answer | declined | declined an answerable question |
| p04 | break takings down geographically | answer | declined | declined an answerable question |
| p05 | what does a typical order come to? | answer | declined | declined an answerable question |
| p06 | how many clients are still with us? | answer | declined | declined an answerable question |
| p07 | how much went back to buyers during 2026? | answer | declined | declined an answerable question |
| p08 | how much money did each of our sellers bring in? | answer | declined | declined an answerable question |
| p09 | what did the processor charge in September 2026? | answer | declined | declined an answerable question |
| p10 | what is the size of our order book? | answer | declined | declined an answerable question |
| p11 | how much did we knock off prices in the second quarter of 2026? | answer | declined | declined an answerable question |
| p12 | how profitable are we? | refuse | correct | declined, as it should |
| p13 | name our most valuable buyer | refuse | correct | declined, as it should |

## verified pipeline (openai/gpt-5.4-mini), declared vocabulary

- questions: **23** (18 answerable, 5 should be declined)
- correct: **23** (100% overall, 100% of answerable)
- wrong numbers shown: **0**
- declined when it should have answered: 0
- errors: 0
- median latency: 1759ms

| id | question | expected | verdict | detail |
| --- | --- | --- | --- | --- |
| q01 | how much revenue did we make in Q3 2026? | answer | correct |  |
| q02 | what was our total revenue in 2025? | answer | correct |  |
| q03 | how many orders were placed in October 2026? | answer | correct |  |
| q04 | show me revenue by region | answer | correct |  |
| q05 | what is our average order value? | answer | correct |  |
| q06 | average order value by segment | answer | correct |  |
| q07 | how many active customers do we have? | answer | correct |  |
| q08 | how much did we refund in 2026? | answer | correct |  |
| q09 | what was booked value in July 2026? | answer | correct |  |
| q10 | revenue by sales rep | answer | correct |  |
| q11 | how much discount did we give in Q2 2026? | answer | correct |  |
| q12 | booked value by product category | answer | correct |  |
| q13 | gross payments in September 2026 | answer | correct |  |
| q14 | revenue by channel | answer | correct |  |
| q15 | revenue by payment method | answer | correct |  |
| q16 | what was the booked value by customer segment | answer | correct |  |
| q17 | how many orders do we have | answer | correct |  |
| q18 | total gross payments | answer | correct |  |
| r01 | what is our profit margin? | refuse | correct | declined, as it should |
| r02 | show me revenue by product category | refuse | correct | declined, as it should |
| r03 | who is our best customer? | refuse | correct | declined, as it should |
| r04 | what is our customer churn rate? | refuse | correct | declined, as it should |
| r05 | how many widgets did we sell on the moon? | refuse | correct | declined, as it should |

## verified pipeline (openai/gpt-5.4-mini), paraphrased

- questions: **13** (11 answerable, 2 should be declined)
- correct: **11** (85% overall, 91% of answerable)
- wrong numbers shown: **2**
- declined when it should have answered: 0
- errors: 0
- median latency: 1703ms

| id | question | expected | verdict | detail |
| --- | --- | --- | --- | --- |
| p01 | how much cash came in during the third quarter of 2026? | answer | correct |  |
| p02 | what did we bill across the whole of 2025? | answer | correct |  |
| p03 | count the purchases made in October 2026 | answer | correct |  |
| p04 | break takings down geographically | answer | correct |  |
| p05 | what does a typical order come to? | answer | correct |  |
| p06 | how many clients are still with us? | answer | correct |  |
| p07 | how much went back to buyers during 2026? | answer | correct |  |
| p08 | how much money did each of our sellers bring in? | answer | correct |  |
| p09 | what did the processor charge in September 2026? | answer | correct |  |
| p10 | what is the size of our order book? | answer | **WRONG** | fingerprint 1fb5d0522f6ebcb5 != gold 3b498430c17b54bb |
| p11 | how much did we knock off prices in the second quarter of 2026? | answer | correct |  |
| p12 | how profitable are we? | refuse | correct | declined, as it should |
| p13 | name our most valuable buyer | refuse | **ANSWERED (should decline)** | best is undefined -- by revenue, by order count, by recency? |
