/** The audit trail, rendered.
 *
 * The API already returns everything needed to check an answer instead of
 * taking it on faith -- how many candidates ran, how many were genuinely
 * different queries, which SQL was executed, and what the rival answers were.
 * This page's only job is to put all of that on screen next to the number,
 * including when the answer is a refusal. A UI that showed just the number
 * would throw away the thing the project is about.
 */

import { useEffect, useRef, useState } from 'react'

import { ask, health, type Answer, type Health, type Rival } from './api'

const EXAMPLES: { question: string; shows: string }[] = [
  { question: 'how much revenue did we make in Q3 2026?', shows: 'the straight case' },
  { question: 'show me revenue by region', shows: 'a breakdown, joined four ways' },
  { question: 'how much cash came in during the third quarter of 2026?', shows: 'words the rules never declared' },
  { question: 'who is our best customer?', shows: 'refused: best by what?' },
  { question: 'show me revenue by product category', shows: 'refused: a declared trap' },
  { question: 'what is our profit margin?', shows: 'refused: nobody defined margin' },
]

/** Decimals arrive as strings so they do not pick up binary rounding. Group
 *  them for reading, but never reformat the digits themselves. */
function show(value: unknown): string {
  if (value === null || value === undefined) return '—'
  const text = String(value)
  if (!/^-?\d+(\.\d+)?$/.test(text)) return text
  const [whole, fraction] = text.split('.')
  const grouped = Number(whole).toLocaleString('en-US')
  return fraction ? `${grouped}.${fraction}` : grouped
}

function Badge({ answer }: { answer: Answer }) {
  if (!answer.answered) return <span className="badge refused">refused</span>
  if (!answer.verified) return <span className="badge unverified">unverified</span>
  return <span className="badge verified">verified</span>
}

function Headline({ answer }: { answer: Answer }) {
  const single = answer.rows.length === 1 && answer.columns.length === 1
  // A clarification says the same thing in a more useful shape, so the plain
  // reason would only be read twice.
  if (!answer.answered) {
    return answer.clarify ? null : <p className="reason">{answer.reason}</p>
  }
  return (
    <>
      {single ? (
        <p className="figure">{show(answer.rows[0][0])}</p>
      ) : (
        <Table answer={answer} />
      )}
      {!answer.verified && <p className="reason">{answer.reason}</p>}
    </>
  )
}

function Table({ answer }: { answer: Answer }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {answer.columns.map((c, i) => (
              <th key={i}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {answer.rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j} className={/^-?\d+(\.\d+)?$/.test(String(cell)) ? 'num' : ''}>
                  {show(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {answer.truncated && <p className="note">truncated by the row limit</p>}
    </div>
  )
}

function Agreement({ answer }: { answer: Answer }) {
  const lost = answer.rivals.reduce((n, r) => n + r.votes, 0)
  const won = answer.ran - lost
  if (answer.ran === 0) return null
  return (
    <section className="agreement">
      <div className="bar" aria-hidden>
        {Array.from({ length: answer.ran }, (_, i) => (
          <span key={i} className={i < won ? 'vote won' : 'vote lost'} />
        ))}
      </div>
      <p>
        <strong>
          {won} of {answer.ran}
        </strong>{' '}
        candidates agreed, from {answer.distinct_queries} genuinely different{' '}
        {answer.distinct_queries === 1 ? 'query' : 'queries'}
        {answer.drafted > answer.ran && <> ({answer.drafted - answer.ran} never ran)</>}
        {answer.answered && <> · confidence {Math.round(answer.confidence * 100)}%</>}
      </p>
    </section>
  )
}

function Sql({ sql, label }: { sql: string; label: string }) {
  return (
    <figure className="sql">
      <figcaption>{label}</figcaption>
      <pre>{sql.trim()}</pre>
    </figure>
  )
}

function Rivals({ rivals }: { rivals: Rival[] }) {
  if (rivals.length === 0) return null
  return (
    <details className="panel">
      <summary>
        {rivals.length} answer{rivals.length === 1 ? '' : 's'} that lost
      </summary>
      <p className="note">
        Kept on purpose. When defensible queries disagree, the disagreement is
        the most useful thing on the page.
      </p>
      {rivals.map((rival) => (
        <div key={rival.fingerprint} className="rival">
          <p>
            <strong>{show(rival.first_row[0])}</strong>
            {rival.first_row.length > 1 && <> …</>} · {rival.votes} vote
            {rival.votes === 1 ? '' : 's'} · {rival.row_count} row
            {rival.row_count === 1 ? '' : 's'}
          </p>
          <pre>{rival.sql.trim()}</pre>
        </div>
      ))}
    </details>
  )
}

function Problems({ problems }: { problems: string[] }) {
  if (problems.length === 0) return null
  return (
    <details className="panel">
      <summary>
        {problems.length} candidate{problems.length === 1 ? '' : 's'} thrown out
      </summary>
      <ul>
        {problems.map((p, i) => (
          <li key={i}>{p}</li>
        ))}
      </ul>
    </details>
  )
}

/** Clicking a measure re-asks the question with that measure named, which is
 *  exactly what disarms the clarity check. */
function nameTheMeasure(question: string, measure: string): string {
  const stripped = question.trim().replace(/\?+$/, '').trim()
  return `${stripped} by ${measure}?`
}

export default function App() {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [service, setService] = useState<Health | null>(null)
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    health().then(setService, () => setService(null))
  }, [])

  async function submit(text: string) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    setQuestion(trimmed)
    setBusy(true)
    setError(null)
    try {
      setAnswer(await ask(trimmed))
    } catch (e) {
      setAnswer(null)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      input.current?.focus()
    }
  }

  return (
    <main>
      <header>
        <h1>Ask your database</h1>
        <p>
          Five candidate queries are drafted for every question, all of them
          run, and the answer is only shown when enough of them agree. When
          they do not, you get the disagreement instead of a number.
        </p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          submit(question)
        }}
      >
        <input
          ref={input}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="how much revenue did we make in Q3 2026?"
          aria-label="your question"
          autoFocus
        />
        <button type="submit" disabled={busy || question.trim() === ''}>
          {busy ? 'checking…' : 'ask'}
        </button>
      </form>

      <ul className="examples">
        {EXAMPLES.map((e) => (
          <li key={e.question}>
            <button type="button" onClick={() => submit(e.question)} disabled={busy}>
              {e.question}
            </button>
            <span>{e.shows}</span>
          </li>
        ))}
      </ul>

      {error && (
        <section className="card error">
          <h2>the request failed</h2>
          <p className="reason">{error}</p>
          <p className="note">
            The API should be on :8000 — <code>cd api &amp;&amp; .venv/bin/uvicorn
            app.main:app --reload</code>
          </p>
        </section>
      )}

      {answer && (
        <section className="card">
          <div className="verdict">
            <Badge answer={answer} />
            <span className="asked">{answer.question}</span>
            <span className="elapsed">{(answer.elapsed_ms / 1000).toFixed(1)}s</span>
          </div>

          <Headline answer={answer} />

          {answer.clarify && (
            <div className="clarify">
              <p>{answer.clarify.asks}</p>
              <div>
                {answer.clarify.options.map((option) => (
                  <button
                    key={option}
                    type="button"
                    onClick={() => submit(nameTheMeasure(answer.question, option))}
                  >
                    {option}
                  </button>
                ))}
              </div>
            </div>
          )}

          <Agreement answer={answer} />
          {answer.sql && (
            <Sql
              sql={answer.sql}
              label={answer.answered ? 'the query that ran' : 'what it would have said'}
            />
          )}
          <Rivals rivals={answer.rivals} />
          <Problems problems={answer.problems} />
        </section>
      )}

      <footer>
        {service ? (
          <>
            drafted by {service.model} · connected as {service.connected_as} ·
            read only {service.read_only} · {show(service.orders)} orders in the
            warehouse
            {!service.model_key_set && <> · no API key set</>}
          </>
        ) : (
          <>api unreachable on :8000</>
        )}
      </footer>
    </main>
  )
}
