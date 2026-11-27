import { describe, expect, it } from 'vitest'

import { nameTheMeasure, show } from './format'

describe('show', () => {
  it('groups a long number without touching its digits', () => {
    expect(show('91650755.41')).toBe('91,650,755.41')
  })

  it('keeps trailing zeros, because money has two decimal places', () => {
    // 7476107.80 must not become 7,476,107.8: the API sent a string on
    // purpose and reformatting it as a float is how cents go missing.
    expect(show('7476107.80')).toBe('7,476,107.80')
  })

  it('leaves text alone', () => {
    expect(show('Orchardgate Systems')).toBe('Orchardgate Systems')
  })

  it('does not mangle an ISO date into a number', () => {
    expect(show('2026-09-30')).toBe('2026-09-30')
  })

  it('shows a dash for null, which is not the same as zero', () => {
    expect(show(null)).toBe('—')
    expect(show(undefined)).toBe('—')
    expect(show(0)).toBe('0')
  })

  it('handles negatives', () => {
    expect(show('-1234.5')).toBe('-1,234.5')
  })
})

describe('nameTheMeasure', () => {
  it('names the measure where the vagueness was', () => {
    expect(nameTheMeasure('who is our best customer?', 'revenue')).toBe(
      'who is our best customer by revenue?',
    )
  })

  it('does not leave two question marks', () => {
    expect(nameTheMeasure('which product sells the most??', 'orders')).toBe(
      'which product sells the most by orders?',
    )
  })

  it('adds the question mark a question was missing', () => {
    expect(nameTheMeasure('name our most valuable buyer', 'booked value')).toBe(
      'name our most valuable buyer by booked value?',
    )
  })
})
