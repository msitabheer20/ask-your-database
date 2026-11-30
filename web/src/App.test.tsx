/** What the page has to get right, with the API stubbed.
 *
 * The backend is already covered by 270 python tests, so these are about the
 * one thing only this layer can get wrong: showing an answer as more
 * trustworthy than it is. A number rendered without its agreement, a refusal
 * styled as an answer, or a stale result left on screen after a failure are
 * all quiet lies, and none of them would fail a backend test.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import type { Answer, Health } from './api'

const HEALTH: Health = {
  status: 'ok',
  orders: 20000,
  connected_as: 'ayd_ro',
  read_only: 'on',
  drafter: 'openai',
  model: 'gpt-5.4-mini',
  model_key_set: true,
}

const BLANK: Answer = {
  question: '',
  answered: false,
  verified: true,
  reason: '',
  refusal: '',
  confidence: 0,
  sql: null,
  columns: [],
  rows: [],
  truncated: false,
  clarify: null,
  drafted: 0,
  ran: 0,
  distinct_queries: 0,
  rivals: [],
  problems: [],
  elapsed_ms: 0,
}

const answer = (partial: Partial<Answer>): Answer => ({ ...BLANK, ...partial })

const ok = (data: unknown) =>
  ({ ok: true, status: 200, json: async () => data }) as Response

/** Stands in for the API. Returns the queued answers in order and records
 *  every question asked, so the re-ask flows can be checked. */
function server(...queued: Answer[]) {
  const asked: string[] = []
  const queue = [...queued]
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/health') return ok(HEALTH)
      const body = JSON.parse(String(init?.body)) as { question: string }
      asked.push(body.question)
      return ok(queue.shift() ?? BLANK)
    }),
  )
  return asked
}

const clickExample = (question: string) =>
  userEvent.click(screen.getByRole('button', { name: question }))

afterEach(() => vi.unstubAllGlobals())

// --- a verified answer -----------------------------------------------------

const VERIFIED = answer({
  question: 'how much revenue did we make in Q3 2026?',
  answered: true,
  verified: true,
  confidence: 1,
  sql: 'SELECT SUM(p.net_amount) FROM sales.payments AS p',
  columns: ['revenue'],
  rows: [['7476107.79']],
  drafted: 5,
  ran: 5,
  distinct_queries: 3,
  elapsed_ms: 2100,
})

describe('a verified answer', () => {
  it('shows the figure, the agreement behind it, and the query that ran', async () => {
    server(VERIFIED)
    render(<App />)
    await clickExample('how much revenue did we make in Q3 2026?')

    expect(await screen.findByText('7,476,107.79')).toBeInTheDocument()
    expect(screen.getByText('verified')).toBeInTheDocument()
    expect(screen.getByText(/5 of 5/)).toBeInTheDocument()
    expect(screen.getByText(/3 genuinely different queries/)).toBeInTheDocument()
    expect(screen.getByText(/confidence 100%/)).toBeInTheDocument()
    expect(screen.getByText(/SELECT SUM\(p\.net_amount\)/)).toBeInTheDocument()
  })

  it('never shows a number without saying how many candidates agreed', async () => {
    // The whole argument of the project is that a figure on its own is not
    // worth much. If this ever renders alone, the page is lying by omission.
    server(VERIFIED)
    render(<App />)
    await clickExample('how much revenue did we make in Q3 2026?')

    await screen.findByText('7,476,107.79')
    expect(screen.getByText(/candidates agreed/)).toBeInTheDocument()
  })
})

// --- agreement that is not evidence ----------------------------------------

describe('an answer from candidates that all wrote the same query', () => {
  it('is marked unverified and says why', async () => {
    server(
      answer({
        question: 'show me revenue by region',
        answered: true,
        verified: false,
        confidence: 1,
        reason: 'every candidate wrote the same query, so this number is not independently confirmed',
        columns: ['region', 'revenue'],
        rows: [
          ['APAC', '10627830.95'],
          ['DACH', '19544563.61'],
        ],
        drafted: 5,
        ran: 5,
        distinct_queries: 1,
      }),
    )
    render(<App />)
    await clickExample('show me revenue by region')

    expect(await screen.findByText('unverified')).toBeInTheDocument()
    expect(screen.getByText(/not independently confirmed/)).toBeInTheDocument()
    expect(screen.getByText(/1 genuinely different query\b/)).toBeInTheDocument()
  })

  it('renders the breakdown as a table with the numbers grouped', async () => {
    server(
      answer({
        question: 'show me revenue by region',
        answered: true,
        columns: ['region', 'revenue'],
        rows: [['APAC', '10627830.95']],
        ran: 5,
        distinct_queries: 2,
      }),
    )
    render(<App />)
    await clickExample('show me revenue by region')

    const table = await screen.findByRole('table')
    expect(within(table).getByText('APAC')).toBeInTheDocument()
    expect(within(table).getByText('10,627,830.95')).toBeInTheDocument()
  })
})

// --- refusals --------------------------------------------------------------

describe('a refusal', () => {
  it('shows the reason and no figure', async () => {
    server(
      answer({
        question: 'show me revenue by product category',
        reason:
          'hazard: joins order_items, payments in one scope: joining payments to order_items multiplies every payment',
        problems: ['hazard: order_items, payments'],
        drafted: 5,
        ran: 0,
      }),
    )
    render(<App />)
    await clickExample('show me revenue by product category')

    expect(await screen.findByText('refused')).toBeInTheDocument()
    expect(screen.getByText(/multiplies every payment/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByText(/1 candidate thrown out/)).toBeInTheDocument()
  })

  it('names the class of refusal beside the badge', async () => {
    server(
      answer({
        question: 'how much revenue did we make in Q3 2026?',
        reason: 'split decision: 2 candidates each for 2 different answers',
        refusal: 'split_decision',
        drafted: 5,
        ran: 4,
      }),
    )
    render(<App />)
    await clickExample('how much revenue did we make in Q3 2026?')

    expect(await screen.findByText('refused')).toBeInTheDocument()
    // Underscores are for the wire, not for reading.
    expect(screen.getByText('split decision')).toBeInTheDocument()
  })

  it('offers the measures a vague question could have meant', async () => {
    server(
      answer({
        question: 'who is our best customer?',
        reason: "'best' ranked by which measure? name one of: revenue, orders",
        clarify: {
          term: 'best',
          asks: 'ranked by which measure?',
          options: ['revenue', 'orders'],
        },
      }),
    )
    render(<App />)
    await clickExample('who is our best customer?')

    expect(await screen.findByText('ranked by which measure?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'revenue' })).toBeInTheDocument()
    // The prose version of the same thing would only be read twice.
    expect(screen.queryByText(/name one of: revenue, orders/)).not.toBeInTheDocument()
  })

  it('re-asks with the measure named when one is picked', async () => {
    const asked = server(
      answer({
        question: 'who is our best customer?',
        clarify: { term: 'best', asks: 'ranked by which measure?', options: ['revenue'] },
      }),
      answer({
        question: 'who is our best customer by revenue?',
        answered: true,
        columns: ['company_name'],
        rows: [['Orchardgate Systems']],
        ran: 5,
        distinct_queries: 2,
        confidence: 0.8,
      }),
    )
    render(<App />)
    await clickExample('who is our best customer?')
    await userEvent.click(await screen.findByRole('button', { name: 'revenue' }))

    expect(await screen.findByText('Orchardgate Systems')).toBeInTheDocument()
    expect(asked).toEqual([
      'who is our best customer?',
      'who is our best customer by revenue?',
    ])
  })
})

// --- the answers that lost -------------------------------------------------

describe('rival answers', () => {
  it('are kept on the page, with the query that produced each one', async () => {
    server(
      answer({
        question: 'how much revenue did we make in Q3 2026?',
        answered: true,
        confidence: 0.6,
        columns: ['revenue'],
        rows: [['91650755.41']],
        ran: 5,
        distinct_queries: 5,
        rivals: [
          {
            fingerprint: '03269140ff9bfb9e',
            votes: 2,
            row_count: 1,
            first_row: ['276573284.38'],
            sql: 'SELECT SUM(p.net_amount) FROM sales.payments AS p JOIN sales.order_items',
          },
        ],
      }),
    )
    render(<App />)
    await clickExample('how much revenue did we make in Q3 2026?')

    expect(await screen.findByText('91,650,755.41')).toBeInTheDocument()
    expect(screen.getByText('276,573,284.38')).toBeInTheDocument()
    expect(screen.getByText(/1 answer that lost/)).toBeInTheDocument()
    expect(screen.getByText(/JOIN sales.order_items/)).toBeInTheDocument()
    expect(screen.getByText(/3 of 5/)).toBeInTheDocument()
  })
})

// --- when the API is not there ---------------------------------------------

describe('a failed request', () => {
  it('says so and does not leave the previous answer on screen', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(ok(HEALTH))
        .mockResolvedValueOnce(ok(VERIFIED))
        .mockResolvedValueOnce({
          ok: false,
          status: 500,
          statusText: 'Internal Server Error',
          text: async () => 'the database went away',
        } as Response),
    )
    render(<App />)
    await clickExample('how much revenue did we make in Q3 2026?')
    expect(await screen.findByText('7,476,107.79')).toBeInTheDocument()

    await clickExample('show me revenue by region')
    expect(await screen.findByText('the request failed')).toBeInTheDocument()
    expect(screen.getByText(/the database went away/)).toBeInTheDocument()
    expect(screen.queryByText('7,476,107.79')).not.toBeInTheDocument()
  })

  it('reports the model and the connection in the footer when health answers', async () => {
    server()
    render(<App />)
    expect(await screen.findByText(/drafted by gpt-5.4-mini/)).toBeInTheDocument()
    expect(screen.getByText(/connected as ayd_ro/)).toBeInTheDocument()
  })

  it('says the api is unreachable when health does not answer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('connection refused')))
    render(<App />)
    expect(await screen.findByText(/api unreachable/)).toBeInTheDocument()
  })
})

// --- the form --------------------------------------------------------------

describe('the question box', () => {
  it('will not submit an empty question', async () => {
    server()
    render(<App />)
    expect(screen.getByRole('button', { name: 'ask' })).toBeDisabled()

    await userEvent.type(screen.getByLabelText('your question'), '   ')
    expect(screen.getByRole('button', { name: 'ask' })).toBeDisabled()
  })

  it('asks what was typed', async () => {
    const asked = server(answer({ question: 'how many orders do we have', answered: true }))
    render(<App />)
    await userEvent.type(screen.getByLabelText('your question'), 'how many orders do we have')
    await userEvent.click(screen.getByRole('button', { name: 'ask' }))

    expect(asked).toEqual(['how many orders do we have'])
  })
})
