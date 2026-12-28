// Pure helpers for bulk rostering, shared by the modal preview and tests.
// Weekdays use Monday=0 .. Sunday=6, matching the backend BulkAssignRequest.

export function expandBulkDates(
  dateStart: string,
  dateEnd: string,
  weekdays: number[],
): string[] {
  if (!dateStart || !dateEnd || dateEnd < dateStart) return []
  const wanted = new Set(weekdays)
  const out: string[] = []
  const cursor = new Date(`${dateStart}T00:00:00Z`)
  const last = new Date(`${dateEnd}T00:00:00Z`)
  while (cursor <= last) {
    const jsDay = cursor.getUTCDay() // 0=Sun
    const mondayFirst = jsDay === 0 ? 6 : jsDay - 1
    if (wanted.has(mondayFirst)) out.push(cursor.toISOString().slice(0, 10))
    cursor.setUTCDate(cursor.getUTCDate() + 1)
  }
  return out
}

export function bulkCellCount(
  staffCount: number,
  dateStart: string,
  dateEnd: string,
  weekdays: number[],
): number {
  return staffCount * expandBulkDates(dateStart, dateEnd, weekdays).length
}

/** Mirrors the backend caps so the UI refuses before a doomed request. */
export function bulkAssignError(input: {
  staffCount: number
  shiftType: string
  dateStart: string
  dateEnd: string
  weekdays: number[]
}): string | null {
  if (!input.shiftType) return 'select_shift'
  if (input.staffCount === 0) return 'select_staff'
  if (!input.dateStart || !input.dateEnd || input.dateEnd < input.dateStart) {
    return 'bad_range'
  }
  if (input.weekdays.length === 0) return 'select_days'
  const cells = bulkCellCount(
    input.staffCount, input.dateStart, input.dateEnd, input.weekdays)
  if (cells === 0) return 'no_matching_dates'
  if (cells > 1000) return 'too_many_cells'
  return null
}
