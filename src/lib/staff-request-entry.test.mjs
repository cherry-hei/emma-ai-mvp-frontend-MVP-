import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

// Issue #19: staff could see old requests but had no way to submit a new
// one - api.createLeaveRequest existed with no caller. Guard the entry
// point so the chain staff form -> POST /leave-requests stays wired.
test('staff profile has a new-request form that submits via createLeaveRequest', () => {
  const text = readFileSync(
    new URL('../app/staff-app/components/screens/ProfileScreen.tsx', import.meta.url),
    'utf8',
  )
  assert.ok(text.includes('api.createLeaveRequest'))
  assert.ok(text.includes("t('sa_new_request')"))
  assert.ok(text.includes('<NewRequestForm'))
  // AL always available; DO gated on the published duty window.
  assert.ok(text.includes('<option value="AL">'))
  assert.ok(text.includes('disabled={!doOpen}'))
  // SL submits through the same endpoint; backend opens the Alert incident.
  assert.ok(text.includes('<option value="SL">'))
  assert.ok(text.includes("'/request-windows/duty'"))
  // List refreshes after a successful submit so the pending row shows.
  assert.ok(text.includes('onSubmitted'))
})
