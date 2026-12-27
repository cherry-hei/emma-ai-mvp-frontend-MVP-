import test from 'node:test'
import assert from 'node:assert/strict'
import { hkDateString, hkDatePlusDays } from './hkDate.ts'

test('hkDateString uses Hong Kong date, not UTC', () => {
  // 2026-12-27T16:30:00Z is 2026-12-28 00:30 in Hong Kong.
  assert.equal(hkDateString(new Date('2026-12-27T16:30:00Z')), '2026-12-28')
  // 2026-12-27T15:59:59Z is still 2026-12-27 23:59 in Hong Kong.
  assert.equal(hkDateString(new Date('2026-12-27T15:59:59Z')), '2026-12-27')
})

test('hkDatePlusDays shifts the Hong Kong date', () => {
  assert.equal(hkDatePlusDays(1, new Date('2026-12-27T16:30:00Z')), '2026-12-29')
  assert.equal(hkDatePlusDays(-1, new Date('2026-12-27T16:30:00Z')), '2026-12-27')
})
