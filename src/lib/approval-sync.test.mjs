import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { readJsonBody } from './api-response.js'
const page = readFileSync(new URL('../app/approval/page.tsx', import.meta.url), 'utf8')
const client = readFileSync(new URL('./api.ts', import.meta.url), 'utf8')
test('valid JSON including explicit zero is preserved', async () => {
  assert.deepEqual(await readJsonBody(new Response('{"total":0}')), {total:0})
})
test('empty and interrupted 200 results are not accepted as saved', async () => {
  await assert.rejects(readJsonBody(new Response('')), /not confirmed/)
  await assert.rejects(readJsonBody(new Response('{"ok":')), /not confirmed/)
})
test('non-JSON errors never expose an HTML response as a successful write', async () => {
  await assert.rejects(readJsonBody(new Response('<html>failure</html>')), /invalid response/)
})
test('recommendation uses the dedicated endpoint and required reason, never PATCH review', () => {
  assert.match(client, /recommendLeaveRequest:[\s\S]*?\/recommendation[\s\S]*?method: 'POST'/)
  assert.match(page, /await api\.recommendLeaveRequest\(id/)
  assert.doesNotMatch(page, /recommend_approve.*return 'review'/)
  assert.match(page, /推薦理由必填/)
})
test('dialog reasons survive failed saves and responses are scoped to identity and filters', () => {
  assert.match(page, /if \(saved\) setShowRejectModal\(false\)/)
  assert.match(page, /if \(saved\) setShowRecommendModal\(false\)/)
  assert.match(page, /generation !== loads\.current/)
  assert.match(page, /originatingScope !== activeScope\.current/)
  assert.match(page, /setRows\(\[\]\)/)
})
test('settings rules are not duplicated in the sidebar or fake alert badges', () => {
  const sidebar=readFileSync(new URL('../components/layout/Sidebar.tsx', import.meta.url),'utf8')
  assert.match(sidebar, /if \(!canOpenRoute\(user\?\.role, 'facility.settings'\) && canOpenRoute\(user\?\.role, 'task_codes'\)\)/)
  assert.doesNotMatch(sidebar, /key: 'nav_shiftcodes'.*path:/)
  assert.doesNotMatch(sidebar, /badge: '3'/)
})
test('badge definitions: bell counts active alerts, approval menu counts pending list', () => {
  const topNav = readFileSync(new URL('../components/layout/TopNav.tsx', import.meta.url), 'utf8')
  const sidebar = readFileSync(new URL('../components/layout/Sidebar.tsx', import.meta.url), 'utf8')
  // Bell opens Alert Centre, so its badge is the active-alert rows, never
  // the accumulating unread inbox (live: bell 30 vs Alert Centre 0).
  assert.match(topNav, /api\.alerts\(\)/)
  assert.doesNotMatch(topNav, /myNotifications/)
  // Approval menu badge counts the same unfiltered pending list the
  // Approval Centre tab counts (live: Pending 18, menu had no badge).
  assert.match(sidebar, /api\.leaveRequests\(\{ group: 'pending' \}\)/)
  assert.match(sidebar, /path === ROUTES\.approval && pendingApproval/)
})

test('alert centre count shares bell source and never fakes zero', () => {
  const alertPage = readFileSync(new URL('../app/alert/page.tsx', import.meta.url), 'utf8')
  // Live: bell 11 (api.alerts) vs Alert Centre 0. Page coupled alerts to
  // stats/resolved/dashboard via Promise.all and initialised to [], so a
  // sibling failure discarded good alerts and displayed a fake zero.
  assert.match(alertPage, /Promise\.allSettled/)
  assert.doesNotMatch(alertPage, /Promise\.all\(\[\s*api\.alerts/)
  assert.match(alertPage, /useState<AlertItem\[\] \| null>\(null\)/)
  assert.match(alertPage, /alerts === null/)
  assert.match(alertPage, /setInterval\(load, 30_000\)/)
})
