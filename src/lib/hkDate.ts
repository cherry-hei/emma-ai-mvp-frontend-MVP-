/**
 * Hong Kong calendar-date helpers.
 *
 * `new Date().toISOString().slice(0, 10)` is the UTC date, so between
 * 00:00 and 08:00 Hong Kong time it still reports yesterday. All
 * "today" values shown to Hong Kong users must go through here.
 */
const HK_TIME_ZONE = 'Asia/Hong_Kong'

const hkDateFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: HK_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})

/** Calendar date in Asia/Hong_Kong as YYYY-MM-DD. */
export function hkDateString(value: Date = new Date()): string {
  return hkDateFormat.format(value)
}

/** Today's date in Asia/Hong_Kong as YYYY-MM-DD. */
export function hkToday(): string {
  return hkDateString()
}

/** Hong Kong date `days` from today (negative for past) as YYYY-MM-DD. */
export function hkDatePlusDays(days: number, from: Date = new Date()): string {
  const [year, month, day] = hkDateString(from).split('-').map(Number)
  const shifted = new Date(Date.UTC(year, month - 1, day + days))
  return shifted.toISOString().slice(0, 10)
}
