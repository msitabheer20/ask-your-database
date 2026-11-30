/** The shape of what POST /ask returns, mirroring api/app/ask.py.
 *
 * Every field here exists so the answer can be checked rather than trusted,
 * which is why the UI renders almost all of them instead of just the number.
 */

export type Clarification = {
  term: string
  asks: string
  options: string[]
}

export type Rival = {
  fingerprint: string
  votes: number
  row_count: number
  first_row: unknown[]
  sql: string
}

export type Answer = {
  question: string
  answered: boolean
  verified: boolean
  reason: string
  /** One of vote.Refusal, '' when nothing was refused. `reason` is the prose
   *  for the person asking; this is the class of doubt, stable enough to
   *  group or chart by. */
  refusal: string
  confidence: number
  sql: string | null
  columns: string[]
  rows: unknown[][]
  truncated: boolean
  clarify: Clarification | null
  drafted: number
  ran: number
  distinct_queries: number
  rivals: Rival[]
  problems: string[]
  elapsed_ms: number
}

export type Health = {
  status: string
  orders: number
  connected_as: string
  read_only: string
  drafter: string
  model: string
  model_key_set: boolean
}

async function json<T>(url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    // A refusal is a 200 with answered: false, so a non-2xx here is a real
    // fault and should not be dressed up as an answer.
    const detail = await res.text()
    throw new Error(`${res.status} ${res.statusText}: ${detail.slice(0, 300)}`)
  }
  return (await res.json()) as T
}

export const ask = (question: string, candidates?: number) =>
  json<Answer>('/ask', candidates ? { question, candidates } : { question })

export const health = () => json<Health>('/health')
