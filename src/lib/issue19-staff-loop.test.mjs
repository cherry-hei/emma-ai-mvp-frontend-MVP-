import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

// Issue #19 contract checks: the staff-facing wiring must stay connected
// end to end (api client -> backend route -> staff screen), and the mobile
// TopNav must keep its overflow containment. Source-contract style, matching
// approval-ui-contract.test.mjs; behaviour is covered by the backend tests.
const read = (path) => readFile(new URL(path, import.meta.url), 'utf8')

test('staff replacement offers: api client hits /me endpoints', async () => {
  const api = await read('./api.ts')
  assert.match(api, /myReplacementOffers/)
  assert.match(api, /\/me\/replacement-offers/)
  assert.match(api, /respondReplacementOffer/)
  assert.match(api, /method: 'PATCH', body: JSON\.stringify\(\{ accept/)
})

test('staff replacement offers: card accepts/declines and is mounted on Home', async () => {
  const card = await read('../app/staff-app/components/ReplacementOffersCard.tsx')
  assert.match(card, /api\.myReplacementOffers\(\)/)
  assert.match(card, /respond\(offer, true\)/)
  assert.match(card, /respond\(offer, false\)/)
  assert.match(card, /sa_offer_accepted/)
  const home = await read('../app/staff-app/components/screens/HomeScreen.tsx')
  assert.match(home, /<ReplacementOffersCard/)
  const shell = await read('../app/staff-app/components/StaffShell.tsx')
  assert.match(shell, /replacement_offer'\) setActiveTab\('home'\)/)
})

test('push: backend VAPID config fallback is wired into subscribe flow', async () => {
  const push = await read('./push.ts')
  assert.match(push, /resolvePushConfig/)
  assert.match(push, /api\.pushConfigStatus\(\)/)
  assert.match(push, /vapidKey: status\.vapid_key/)
  assert.match(push, /const cfg = await resolvePushConfig\(\)/)
  const prompt = await read('../app/staff-app/components/PushPrompt.tsx')
  assert.match(prompt, /resolvePushConfig\(\)/)
  const api = await read('./api.ts')
  assert.match(api, /pushConfigStatus: \(\) => apiFetch<PushConfigStatus>\('\/me\/push-config'\)/)
})

test('AL/DO balance: Profile shows entitlement/used/pending/remaining', async () => {
  const api = await read('./api.ts')
  assert.match(api, /myLeaveBalance: \(\) => apiFetch<MyLeaveBalance>\('\/me\/leave-balance'\)/)
  const profile = await read('../app/staff-app/components/screens/ProfileScreen.tsx')
  assert.match(profile, /<BalanceCard \/>/)
  assert.match(profile, /sa_balance_entitlement/)
  assert.match(profile, /sa_balance_remaining/)
  assert.match(profile, /sa_balance_unconfigured/)
  assert.match(profile, /line\.remaining \?\? '—'/)
})

test('mobile menu overflow: TopNav/AppShell containment classes present', async () => {
  const topNav = await read('../components/layout/TopNav.tsx')
  assert.match(topNav, /max-w-full[^"]*overflow-x-clip/)
  assert.match(topNav, /min\(calc\(8\.5rem \* var\(--emma-text-scale, 1\)\), 34vw\)/)
  assert.doesNotMatch(topNav, /maxWidth: 'calc\(100vw - 2rem\)'/)
  const shell = await read('../components/layout/AppShell.tsx')
  assert.match(shell, /max-w-\[100dvw\] overflow-x-clip/)
  assert.match(shell, /max-w-\[86vw\] overflow-x-clip/)
  const css = await read('../app/globals.css')
  assert.match(css, /\.emma-topnav \{[^}]*overflow-x: clip/)
})

test('alert centre: page opens EmergencyResolutionModal for cover alerts', async () => {
  const page = await read('../app/alert/page.tsx')
  assert.match(page, /api\.alerts\(\)/)
  assert.match(page, /<EmergencyResolutionModal incidentId=\{handling\}/)
  assert.match(page, /setHandling\(a\.incident_id/)
  const modal = await read('../components/alerts/EmergencyResolutionModal.tsx')
  assert.match(modal, /api\.createReplacementOffers/)
  assert.match(modal, /api\.approveReplacementOffer/)
})
