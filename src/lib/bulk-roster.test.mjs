import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { bulkAssignError, bulkCellCount, expandBulkDates } from './bulk-roster.ts'
import { validateChangePassword } from './account-password.ts'

// 2027-01-04 is a Monday.
test('expandBulkDates filters by weekday (Monday=0)', () => {
  assert.deepEqual(
    expandBulkDates('2027-01-04', '2027-01-10', [0, 1, 2, 3, 4]),
    ['2027-01-04', '2027-01-05', '2027-01-06', '2027-01-07', '2027-01-08'],
  )
  assert.deepEqual(expandBulkDates('2027-01-04', '2027-01-10', [5, 6]),
    ['2027-01-09', '2027-01-10'])
  assert.deepEqual(expandBulkDates('2027-01-10', '2027-01-04', [0]), [])
})

test('bulkCellCount and validation mirror backend caps', () => {
  assert.equal(bulkCellCount(3, '2027-01-04', '2027-01-08', [0, 1, 2, 3, 4]), 15)
  const base = {
    staffCount: 2, shiftType: 'A',
    dateStart: '2027-01-04', dateEnd: '2027-01-08', weekdays: [0, 1, 2, 3, 4],
  }
  assert.equal(bulkAssignError(base), null)
  assert.equal(bulkAssignError({ ...base, shiftType: '' }), 'select_shift')
  assert.equal(bulkAssignError({ ...base, staffCount: 0 }), 'select_staff')
  assert.equal(bulkAssignError({ ...base, dateEnd: '2027-01-01' }), 'bad_range')
  assert.equal(bulkAssignError({ ...base, weekdays: [] }), 'select_days')
  assert.equal(bulkAssignError({ ...base, staffCount: 300 }), 'too_many_cells')
})

test('validateChangePassword mirrors backend rules', () => {
  const base = {
    currentPassword: 'old-password',
    newPassword: 'new-password-1',
    confirmPassword: 'new-password-1',
  }
  assert.equal(validateChangePassword(base), null)
  assert.equal(validateChangePassword({ ...base, currentPassword: '' }), 'current_required')
  assert.equal(validateChangePassword({ ...base, newPassword: 'short', confirmPassword: 'short' }), 'too_short')
  assert.equal(validateChangePassword({ ...base, newPassword: 'old-password', confirmPassword: 'old-password' }), 'same_as_current')
  assert.equal(validateChangePassword({ ...base, confirmPassword: 'different-1' }), 'confirm_mismatch')
})

test('bulk button is enabled and wired to the bulk-assign API', () => {
  const board = readFileSync(new URL('../components/roster/RealRosterBoard.tsx', import.meta.url), 'utf8')
  assert.match(board, /BatchCreateShiftModal/)
  assert.doesNotMatch(board, /批量排更（暫不可用）|Batch Create \(unavailable\)/)
  const modal = readFileSync(new URL('../components/modals/BatchCreateShiftModal.tsx', import.meta.url), 'utf8')
  assert.match(modal, /api\.bulkAssign/)
  assert.doesNotMatch(modal, /simulate/)
  const api = readFileSync(new URL('./api.ts', import.meta.url), 'utf8')
  assert.match(api, /\/shifts\/bulk-assign/)
  assert.match(api, /\/auth\/change-password/)
})

test('change password form is in manager settings and staff profile', () => {
  const settings = readFileSync(new URL('../app/settings/page.tsx', import.meta.url), 'utf8')
  assert.match(settings, /ChangePasswordForm/)
  const profile = readFileSync(
    new URL('../app/staff-app/components/screens/ProfileScreen.tsx', import.meta.url), 'utf8')
  assert.match(profile, /ChangePasswordForm/)
})
