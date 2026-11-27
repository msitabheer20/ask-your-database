/** Formatting rules that have to hold whatever the answer looks like. */

/** Decimals arrive from the API as strings so they do not pick up binary
 *  rounding on the way to the browser. Group them for reading, but never
 *  touch the digits: a money total that changes on screen is a bug, however
 *  small the change. */
export function show(value: unknown): string {
  if (value === null || value === undefined) return '—'
  const text = String(value)
  if (!/^-?\d+(\.\d+)?$/.test(text)) return text
  const [whole, fraction] = text.split('.')
  const grouped = Number(whole).toLocaleString('en-US')
  return fraction ? `${grouped}.${fraction}` : grouped
}

export const isNumeric = (value: unknown) => /^-?\d+(\.\d+)?$/.test(String(value))

/** Clicking a measure re-asks the question with that measure named, which is
 *  exactly what disarms the clarity check on the server. */
export function nameTheMeasure(question: string, measure: string): string {
  const stripped = question.trim().replace(/\?+$/, '').trim()
  return `${stripped} by ${measure}?`
}
