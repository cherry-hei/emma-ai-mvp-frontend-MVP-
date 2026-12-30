// src/lib/api.ts
// Thin typed client for the Emma AI FastAPI backend.
//
// Base URL: NEXT_PUBLIC_API_URL (default http://localhost:8000).
// Auth: every endpoint except /auth/login and /auth/refresh needs a bearer token.
// Sign-in is owned by the /login screen (see AuthContext) via login(). The access
// token is short-lived, so apiFetch transparently swaps the refresh token for a new
// session on a 401 and replays the request once; if that fails it hard-logs-out and
// signals AuthContext to route to /login. Tokens live in localStorage - for a
// higher-security posture, move auth to a server-side BFF with httpOnly cookies.
import type {
  AiStatus, AlertItem, ApiError, ApiStaff, BulkAssignResult, CompareOptionsResponse, ComplianceQaAnswer, CreatePeriodResponse,
  DashboardSummary, EventTrigger, FacilityEvent, FacilityEventType, FutureDebtRow,
  EmergencyAiSuggestion, GeneratedReport, ImportJob, Incident,
  IncidentStats, JobView, KpiOverview, LeaveCategory, LeaveGroup, LeaveRequest, LeaveStats,
  MyAttendance, MyLeaveBalance, MyProfile, MyRoster, MySummary, MyTask, PushConfigStatus, OptimizeResponse, PeriodOut,
  FloorRule, Profile, RatioResult, RegulatoryDoc, ReplacementCandidate, ReplacementOffer, ReportRow,
  RuleDefinition, RuleDefinitionCreate,
  ReportSchedule, ReportType, ResidentCountOut, RoiSettings, RoiSummary, RosterGrid,
  RosterOption, RuleIssue, SessionOut, ShiftDef, StaffAiAnalysis, StaffDetail,
  StaffNotification, StaffQualification, TaskAssignment, TaskDefOut,
  ThresholdMonitor, Unit, ValidationOut, VersionOut,
} from './apiTypes'
import { assertPreviewNetworkAllowed } from './previewGate.js'
import {
  confirmCellUpsert,
  confirmDraftSave,
  confirmLeaveDecision,
  confirmLeaveRecommendation,
  confirmLeaveRevocation,
  confirmFacilityEvent,
  confirmPeriodCreate,
  confirmStaffCreate,
  confirmStaffUpdate,
  readJsonBody,
} from './api-response.js'

const BASE = (process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/+$/, '')
const TOKEN_KEY = 'emma_token'
const REFRESH_KEY = 'emma_refresh'
const SESSION_KEY = 'emma_session'

// Lightweight session snapshot persisted next to the token so the app shell
// (facility name / role / email in the header) can paint instantly on reload,
// before the /auth/me round-trip returns.
export interface StoredSession {
  user_id: string
  email: string | null
  role: string | null
  facility_id: string | null
  facility_name: string | null
}

let cachedToken: string | null = null
let credentialsGeneration = 0

interface CredentialSnapshot {
  generation: number
  token: string | null
  refresh: string | null
}

function readToken(): string | null {
  if (cachedToken) return cachedToken
  if (typeof window !== 'undefined') cachedToken = window.localStorage.getItem(TOKEN_KEY)
  return cachedToken
}

function writeToken(t: string | null): void {
  cachedToken = t
  if (typeof window !== 'undefined') {
    if (t) window.localStorage.setItem(TOKEN_KEY, t)
    else window.localStorage.removeItem(TOKEN_KEY)
  }
}

function readRefresh(): string | null {
  return typeof window !== 'undefined' ? window.localStorage.getItem(REFRESH_KEY) : null
}

function writeRefresh(t: string | null): void {
  if (typeof window === 'undefined') return
  if (t) window.localStorage.setItem(REFRESH_KEY, t)
  else window.localStorage.removeItem(REFRESH_KEY)
}

function writeSession(s: SessionOut | null): void {
  if (typeof window === 'undefined') return
  if (s) {
    const snap: StoredSession = {
      user_id: s.user_id, email: s.email ?? null, role: s.role ?? null,
      facility_id: s.facility_id ?? null, facility_name: s.facility_name ?? null,
    }
    window.localStorage.setItem(SESSION_KEY, JSON.stringify(snap))
  } else {
    window.localStorage.removeItem(SESSION_KEY)
  }
}

/** Update all persisted credentials as one replacement identity generation. */
function storeSession(session: SessionOut | null): void {
  credentialsGeneration += 1
  writeToken(session?.access_token ?? null)
  writeSession(session)
  writeRefresh(session?.refresh_token ?? null)
}

function credentialsSnapshot(): CredentialSnapshot {
  return {
    generation: credentialsGeneration,
    token: readToken(),
    refresh: readRefresh(),
  }
}

function isCurrentCredentials(snapshot: CredentialSnapshot): boolean {
  return credentialsGeneration === snapshot.generation &&
    readToken() === snapshot.token && readRefresh() === snapshot.refresh
}

export function getSession(): StoredSession | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(SESSION_KEY)
    return raw ? (JSON.parse(raw) as StoredSession) : null
  } catch {
    return null
  }
}

export function getToken(): string | null {
  return readToken()
}

export function logout(): void {
  storeSession(null)
}

/**
 * A rule refusal that kept its reasons.
 *
 * The backend answers a blocked write with a list - wrong rank *and* not
 * medication-audited are two separate things to fix - so the UI needs them as
 * data, not one concatenated sentence. Plain failures stay plain `Error`s.
 */
export class ApiRuleError extends Error {
  readonly code: string
  readonly issues: RuleIssue[]

  constructor(message: string, code: string, issues: RuleIssue[]) {
    super(message)
    this.name = 'ApiRuleError'
    this.code = code
    this.issues = issues
  }
}

async function toError(res: Response): Promise<Error> {
  let msg = `${res.status} ${res.statusText}`
  try {
    const body = (await res.json()) as ApiError
    const d = body.detail
    if (typeof d === 'string') return new Error(d)
    msg = d?.message || msg
    if (d?.issues?.length) return new ApiRuleError(msg, d.code, d.issues)
  } catch {
    /* non-JSON body */
  }
  return new Error(msg)
}

export async function login(email: string, password: string): Promise<SessionOut> {
  assertPreviewNetworkAllowed()
  // A later sign-in intent supersedes this one even before either network response
  // arrives, so an earlier response cannot install the wrong account.
  credentialsGeneration += 1
  const beforeLogin = credentialsSnapshot()
  const res = await fetch(`${BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  if (!res.ok) throw await toError(res)
  const session = (await readJsonBody(res)) as SessionOut
  if (!isCurrentCredentials(beforeLogin)) {
    throw new Error('Sign-in was superseded by a newer session action.')
  }
  storeSession(session)
  return session
}

// AuthContext registers a callback here so a dead session (refresh exhausted) can
// drop the app to /login from anywhere, not only on the next mount.
let unauthorizedHandler: (() => void) | null = null
export function onUnauthorized(fn: (() => void) | null): void {
  unauthorizedHandler = fn
}

// Swap the stored refresh token for a fresh session. De-duplicated so a burst of
// parallel 401s triggers only one refresh. Resolves to the new access token, or
// null when there is no refresh token or it has expired.
type RefreshResult = { token: string; snapshot: CredentialSnapshot }
const refreshInFlight = new Map<string, Promise<RefreshResult | null>>()

function refreshAccessToken(snapshot: CredentialSnapshot): Promise<RefreshResult | null> {
  assertPreviewNetworkAllowed()
  if (!snapshot.refresh || !isCurrentCredentials(snapshot)) return Promise.resolve(null)
  // Only requests that received their 401 under the exact same credentials share
  // a refresh. A later login/logout never joins an older session's refresh.
  const key = JSON.stringify([snapshot.generation, snapshot.token, snapshot.refresh])
  const existing = refreshInFlight.get(key)
  if (existing) return existing

  let request: Promise<RefreshResult | null>
  request = (async (): Promise<RefreshResult | null> => {
    try {
      const res = await fetch(`${BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: snapshot.refresh }),
      })
      if (!res.ok) throw new Error('refresh failed')
      const session = (await readJsonBody(res)) as SessionOut
      // A late refresh must not restore credentials after sign-out or replace a
      // newer identity that has signed in while this request was pending.
      if (!isCurrentCredentials(snapshot)) return null
      storeSession(session)
      return { token: session.access_token, snapshot: credentialsSnapshot() }
    } catch {
      return null
    }
  })().finally(() => {
    if (refreshInFlight.get(key) === request) refreshInFlight.delete(key)
  })
  refreshInFlight.set(key, request)
  return request
}

export async function apiFetch<T>(path: string, opts: RequestInit = {}, retry = true): Promise<T> {
  assertPreviewNetworkAllowed()
  return apiFetchForCredentials<T>(path, opts, retry, credentialsSnapshot())
}

async function apiFetchForCredentials<T>(
  path: string,
  opts: RequestInit,
  retry: boolean,
  snapshot: CredentialSnapshot,
  readResponse?: (response: Response) => Promise<T>,
): Promise<T> {
  assertPreviewNetworkAllowed()
  const headers = new Headers(opts.headers)
  if (snapshot.token) headers.set('Authorization', `Bearer ${snapshot.token}`)
  if (opts.body && !headers.has('Content-Type') &&
      (typeof FormData === 'undefined' || !(opts.body instanceof FormData))) {
    headers.set('Content-Type', 'application/json')
  }

  const res = await fetch(`${BASE}${path}`, { cache: 'no-store', ...opts, headers })

  if (res.status === 401) {
    // One silent refresh attempt; if it yields a new token, replay the request once.
    if (retry && isCurrentCredentials(snapshot)) {
      const fresh = await refreshAccessToken(snapshot)
      // Replay only for the identity whose refresh wrote this exact snapshot;
      // an old tenant's 401 must never replay as a newer signed-in user.
      if (fresh && isCurrentCredentials(fresh.snapshot)) {
        return apiFetchForCredentials<T>(path, opts, false, fresh.snapshot, readResponse)
      }
    }
    // A stale request must not log out a person who signed in after it started.
    if (isCurrentCredentials(snapshot)) {
      logout()
      unauthorizedHandler?.()
    }
    throw await toError(res)
  }

  if (!res.ok) throw await toError(res)
  if (res.status === 204 && !readResponse) {
    if (!isCurrentCredentials(snapshot)) throw new Error('Response belongs to a superseded session; please reload.')
    return undefined as T
  }
  const data = readResponse ? await readResponse(res) : (await readJsonBody(res)) as T
  if (!isCurrentCredentials(snapshot)) throw new Error('Response belongs to a superseded session; please reload.')
  return data
}

// ── typed endpoint helpers ───────────────────────────────────────────────────
export const api = {
  me: () => apiFetch<Profile>('/auth/me'),

  // Change own password: backend verifies the current password, then updates
  // via Supabase Auth. Works for manager and staff accounts alike.
  changePassword: (body: { current_password: string; new_password: string }) =>
    apiFetch<{ ok: boolean }>('/auth/change-password', {
      method: 'POST', body: JSON.stringify(body),
    }).then(result => {
      if (result?.ok !== true) throw new Error('Password change was not confirmed.')
      return result
    }),

  listStaff: (params?: { search?: string; rank?: string }) => {
    const q = new URLSearchParams()
    if (params?.search) q.set('search', params.search)
    if (params?.rank && params.rank !== 'ALL') q.set('rank', params.rank)
    const qs = q.toString()
    return apiFetch<ApiStaff[]>(`/staff${qs ? `?${qs}` : ''}`)
  },

  staffDetail: (id: string) => apiFetch<StaffDetail>(`/staff/${id}`),

  // `facility_id` is deliberately not in the body: the API takes it from the
  // caller's profile, so a write can never land in another home.
  createStaff: (body: {
    name: string; name_en?: string; rank: string; employment_type: string
    primary_unit_id?: string; contracted_hours?: number
    is_audited_for_medication?: boolean; is_mentor?: boolean
    gender?: 'M' | 'F'; status?: 'active' | 'inactive'
    // POST returns the raw staff row, not the enriched directory shape - the
    // page re-reads GET /staff afterwards rather than splicing this in.
  }) => apiFetch<unknown>('/staff', {
    method: 'POST', body: JSON.stringify(body),
  }).then(result => confirmStaffCreate(result, body) as { id: string; name: string }),

  // PATCH semantics: only the keys sent are touched, so a capability toggle does
  // not have to round-trip the whole profile and cannot clobber a field another
  // editor changed meanwhile. The API rejects an empty body.
  inviteStaff: (body: { email: string; name: string; rank: string; role: string }) =>
    apiFetch<{ email: string; role: string; staff_id: string; temporary_password: string }>('/staff/invite', {
      method: 'POST', body: JSON.stringify(body),
    }),

  updateStaff: (id: string, patch: {
    name?: string; name_en?: string; rank?: string; employment_type?: string
    primary_unit_id?: string | null; contracted_hours?: number
    is_audited_for_medication?: boolean; is_mentor?: boolean
    gender?: 'M' | 'F'; status?: 'active' | 'inactive'
  }) => apiFetch<unknown>(`/staff/${id}`, {
    method: 'PATCH', body: JSON.stringify(patch),
  }).then(result => confirmStaffUpdate(result, id, patch) as ApiStaff),

  publish: async (versionId: string, digest?: string | null) => {
    const query = digest ? `?reviewed_digest=${encodeURIComponent(digest)}` : ''
    const result = await apiFetch<{ roster_version_id: string; status: string }>(
      `/rosters/${versionId}/publish${query}`, { method: 'POST' })
    if (result?.roster_version_id !== versionId || result.status !== 'published') {
      throw new Error('Publication was not confirmed. Reload the roster to check its status.')
    }
    return result
  },

  rosterPeriods: () => apiFetch<PeriodOut[]>('/roster-periods'),

  rosterVersions: (periodId?: string) =>
    apiFetch<VersionOut[]>(`/roster-versions${periodId ? `?period_id=${periodId}` : ''}`),

  rosterGrid: (periodId: string, opts?: { versionId?: string }) =>
    apiFetch<RosterGrid>(`/rosters/${periodId}${opts?.versionId ? `?version_id=${opts.versionId}` : ''}`),

  // ── period + manual editing + publish workflow ──────────────────────────────
  createPeriod: (body: {
    period_start: string; period_end: string; cycle_type?: string; create_manual_version?: boolean
  }) => apiFetch<unknown>('/roster-periods', {
    method: 'POST', body: JSON.stringify(body),
  }).then(result => confirmPeriodCreate(result, body) as CreatePeriodResponse),

  shiftDefinitions: () => apiFetch<ShiftDef[]>('/shift-definitions'),
  taskDefinitions: () => apiFetch<TaskDefOut[]>('/task-definitions'),

  taskAssignments: (params?: { rosterVersionId?: string; shiftAssignmentId?: string }) => {
    const q = new URLSearchParams()
    if (params?.rosterVersionId) q.set('roster_version_id', params.rosterVersionId)
    if (params?.shiftAssignmentId) q.set('shift_assignment_id', params.shiftAssignmentId)
    return apiFetch<TaskAssignment[]>(`/task-assignments${q.size ? `?${q.toString()}` : ''}`)
  },

  createTaskAssignment: (body: {
    shift_assignment_id: string; task_id: string; start_at?: string; end_at?: string; source_type?: string
    /** Optional escort destination; the server preserves its tenant scope. */
    escort_location?: string | null
  }) => apiFetch<TaskAssignment>('/task-assignments', {
    method: 'POST', body: JSON.stringify(body),
  }),

  updateTaskAssignment: (id: string, body: {
    task_id?: string; start_at?: string | null; end_at?: string | null; source_type?: string
    /** `null` clears the persisted destination under the published API contract. */
    escort_location?: string | null
  }) => apiFetch<TaskAssignment>(`/task-assignments/${id}`, {
    method: 'PATCH', body: JSON.stringify(body),
  }),

  deleteTaskAssignment: (id: string) =>
    apiFetch<void>(`/task-assignments/${id}`, { method: 'DELETE' }),

  facilityEvents: (params?: { dateFrom?: string; dateTo?: string }) => {
    const q = new URLSearchParams()
    if (params?.dateFrom) q.set('date_from', params.dateFrom)
    if (params?.dateTo) q.set('date_to', params.dateTo)
    return apiFetch<FacilityEvent[]>(`/facility-events${q.size ? `?${q.toString()}` : ''}`)
  },

  /** 4.2 - the event types the server validates against, with labels. The
   *  picker reads this so it cannot offer a type the API would reject. */
  facilityEventTypes: () =>
    apiFetch<{ event_types: FacilityEventType[] }>('/facility-events/types')
      .then(r => r.event_types),

  createFacilityEvent: (body: {
    event_type: string; event_date: string; start_at?: string; end_at?: string
    unit_id?: string; title?: string; notes?: string
    staffing_requirements?: Array<{ rank: string; count: number; is_additive?: boolean; notes?: string }>
    assigned_staff_ids?: string[]
  }) => apiFetch<FacilityEvent>('/facility-events', {
    method: 'POST', body: JSON.stringify(body),
  }).then(result => confirmFacilityEvent(result, body) as FacilityEvent),

  updateFacilityEvent: (id: string, body: Partial<{
    event_type: string; event_date: string; start_at: string | null; end_at: string | null
    unit_id: string | null; title: string | null; notes: string | null
    staffing_requirements: Array<{ rank: string; count: number; is_additive?: boolean; notes?: string }>
    assigned_staff_ids: string[]
  }>) => apiFetch<FacilityEvent>(`/facility-events/${id}`, {
    method: 'PATCH', body: JSON.stringify(body),
  }).then(result => confirmFacilityEvent(result, body, id) as FacilityEvent),

  deleteFacilityEvent: (id: string) =>
    apiFetch<void>(`/facility-events/${id}`, { method: 'DELETE' }),

  // ── 4.1 qualifications · 4.3 floor coverage ────────────────────────────────
  staffQualifications: (params?: { staffId?: string; activeOnly?: boolean }) => {
    const q = new URLSearchParams()
    if (params?.staffId) q.set('staff_id', params.staffId)
    if (params?.activeOnly) q.set('active_only', 'true')
    return apiFetch<StaffQualification[]>(`/staff-qualifications${q.size ? `?${q}` : ''}`)
  },

  createStaffQualification: (body: {
    staff_id: string; qualification_type: string; is_active?: boolean
    effective_from?: string | null; expiry_date?: string | null; notes?: string | null
  }) => apiFetch<StaffQualification>('/staff-qualifications', {
    method: 'POST', body: JSON.stringify(body),
  }),

  updateStaffQualification: (id: string, body: Partial<{
    qualification_type: string; is_active: boolean
    effective_from: string | null; expiry_date: string | null; notes: string | null
  }>) => apiFetch<StaffQualification>(`/staff-qualifications/${id}`, {
    method: 'PATCH', body: JSON.stringify(body),
  }),

  deleteStaffQualification: (id: string) =>
    apiFetch<void>(`/staff-qualifications/${id}`, { method: 'DELETE' }),

  floorRules: (params?: { unitId?: string; activeOnly?: boolean }) => {
    const q = new URLSearchParams()
    if (params?.unitId) q.set('unit_id', params.unitId)
    if (params?.activeOnly) q.set('active_only', 'true')
    return apiFetch<FloorRule[]>(`/floor-rules${q.size ? `?${q}` : ''}`)
  },

  createFloorRule: (body: {
    unit_id?: string | null; floor?: string | null
    time_window_start: string; time_window_end: string
    rank: string; min_count: number
    condition_json?: FloorRule['condition_json']; active?: boolean
    effective_from?: string | null; effective_to?: string | null
  }) => apiFetch<FloorRule>('/floor-rules', { method: 'POST', body: JSON.stringify(body) }),

  updateFloorRule: (id: string, body: Partial<{
    unit_id: string | null; floor: string | null
    time_window_start: string; time_window_end: string
    rank: string; min_count: number
    condition_json: FloorRule['condition_json']; active: boolean
    effective_from: string | null; effective_to: string | null
  }>) => apiFetch<FloorRule>(`/floor-rules/${id}`, {
    method: 'PATCH', body: JSON.stringify(body),
  }),

  deleteFloorRule: (id: string) =>
    apiFetch<void>(`/floor-rules/${id}`, { method: 'DELETE' }),

  // POST and PATCH /shifts share the same upsert-cell behavior on the backend.
  upsertCell: (body: {
    roster_version_id: string; staff_id: string; date: string; shift_type: string; tasks?: string[]
  }) => apiFetch<unknown>('/shifts', {
    method: 'PATCH', body: JSON.stringify(body),
  }).then(result => confirmCellUpsert(result) as { assignment_id: string }),

  // Bulk rostering: one shift type x many staff x date range (weekdays
  // Monday=0..Sunday=6). Existing cells are skipped unless overwrite is set;
  // the response reports created/updated/skipped exactly.
  bulkAssign: (body: {
    roster_version_id: string; staff_ids: string[]
    date_start: string; date_end: string; shift_type: string
    weekdays?: number[]; overwrite?: boolean
  }) => apiFetch<BulkAssignResult>('/shifts/bulk-assign', {
    method: 'POST', body: JSON.stringify(body),
  }).then(result => {
    if (!result || typeof result.created !== 'number'
      || typeof result.updated !== 'number' || !Array.isArray(result.skipped)) {
      throw new Error('Bulk assign was not confirmed. Reload the roster to check.')
    }
    return result
  }),

  clearCell: (versionId: string, staffId: string, date: string) => {
    const q = new URLSearchParams({ roster_version_id: versionId, staff_id: staffId, date })
    return apiFetch<void>(`/shifts?${q.toString()}`, { method: 'DELETE' })
  },

  // The current route exposes only `{ ok: true }`, not a durable version/event
  // identity. `confirmDraftSave` consequently fails closed until that contract
  // is upgraded, so the board retains the unsaved UI state rather than flashing
  // a misleading success.
  saveDraft: (versionId: string) =>
    apiFetch<unknown>(`/rosters/${versionId}/save-draft`, { method: 'POST' })
      .then(result => confirmDraftSave(result, versionId) as unknown as { ok: boolean }),

  validateRoster: (versionId: string) =>
    apiFetch<ValidationOut>('/validate-roster', {
      method: 'POST', body: JSON.stringify({ roster_version_id: versionId }),
    }),

  compareOptions: (periodId: string) =>
    apiFetch<CompareOptionsResponse>(`/roster-option-scores/compare/${periodId}`),

  complianceRatio: (date: string, versionId?: string) => {
    const q = new URLSearchParams({ date })
    if (versionId) q.set('roster_version_id', versionId)
    return apiFetch<RatioResult[]>(`/compliance/ratio?${q.toString()}`)
  },

  aiStatus: () => apiFetch<AiStatus>('/ai/status'),

  complianceQa: (body: { question: string; date?: string; roster_version_id?: string; unit_id?: string; intent?: string; explain?: boolean }) =>
    apiFetch<ComplianceQaAnswer>('/ai/compliance-qa', {
      method: 'POST', body: JSON.stringify(body),
    }),

  complianceRuleDefinitions: (ruleCode?: string) => {
    const q = new URLSearchParams()
    if (ruleCode) q.set('rule_code', ruleCode)
    const qs = q.toString()
    return apiFetch<RuleDefinition[]>(
      `/compliance/rule-definitions${qs ? `?${qs}` : ''}`,
    )
  },

  createComplianceRuleDefinition: (body: RuleDefinitionCreate) =>
    apiFetch<RuleDefinition>('/compliance/rule-definitions', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  units: () => apiFetch<Unit[]>('/units'),

  residentCounts: (date?: string) =>
    apiFetch<ResidentCountOut[]>(`/resident-counts${date ? `?date=${date}` : ''}`),

  setResidentCount: (body: { date: string; unit_id: string; care_level?: string; count: number }) =>
    apiFetch<{ ok: boolean }>('/resident-counts', { method: 'POST', body: JSON.stringify(body) }),

  // Async solve - returns a pending job_id; poll job() until status === 'completed'.
  optimizeRoster: (body: { period_id: string; plan_mode?: string; source_version_id?: string }) =>
    apiFetch<OptimizeResponse>('/optimize-roster', {
      method: 'POST',
      body: JSON.stringify({ facility_id: '', ...body }), // facility_id is overridden from the token
    }),

  job: (jobId: string) => apiFetch<JobView>(`/optimization-jobs/${jobId}`),

  // ── Phase 3 · approval centre ───────────────────────────────────────────────
  leaveRequests: (params?: {
    group?: LeaveGroup; category?: LeaveCategory; search?: string
    unitId?: string; dateFrom?: string; dateTo?: string; staffId?: string
  }) => {
    const q = new URLSearchParams()
    if (params?.group) q.set('group', params.group)
    if (params?.category) q.set('category', params.category)
    if (params?.search) q.set('search', params.search)
    if (params?.unitId) q.set('unit_id', params.unitId)
    if (params?.dateFrom) q.set('date_from', params.dateFrom)
    if (params?.dateTo) q.set('date_to', params.dateTo)
    if (params?.staffId) q.set('staff_id', params.staffId)
    const qs = q.toString()
    return apiFetch<LeaveRequest[]>(`/leave-requests${qs ? `?${qs}` : ''}`)
  },

  leaveStats: (on?: string) => apiFetch<LeaveStats>(`/leave-requests/stats${on ? `?date=${encodeURIComponent(on)}` : ''}`),

  createLeaveRequest: (body: {
    staff_id?: string; leave_type: string; date_start: string; date_end: string
    reason?: string; remark?: string; requested_shift_type?: string; document_url?: string
  }) => apiFetch<LeaveRequest>('/leave-requests', {
    method: 'POST', body: JSON.stringify(body),
  }),

  decideLeaveRequest: (id: string, decision: 'approve' | 'reject' | 'review', note?: string) =>
    apiFetch<unknown>(`/leave-requests/${id}`, {
      method: 'PATCH', body: JSON.stringify({ decision, note }),
    }).then(result => confirmLeaveDecision(result, id, decision, note) as LeaveRequest),

  recommendLeaveRequest: (id: string, recommendation: 'approve' | 'reject', reason: string) =>
    apiFetch<unknown>(`/leave-requests/${encodeURIComponent(id)}/recommendation`, {
      method: 'POST', body: JSON.stringify({ recommendation, reason }),
    }).then(result => confirmLeaveRecommendation(result, id, recommendation, reason)),

  revokeLeaveRequest: (id: string, reason: string) =>
    apiFetch<unknown>(`/leave-requests/${id}/revoke`, {
      method: 'POST', body: JSON.stringify({ reason }),
    }).then(result => confirmLeaveRevocation(result, id, reason) as LeaveRequest),

  // ── Phase 3 · alert centre + emergency cover ────────────────────────────────
  incidents: (params?: { status?: string; limit?: number }) => {
    const q = new URLSearchParams()
    if (params?.status) q.set('status', params.status)
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return apiFetch<Incident[]>(`/sl-incidents${qs ? `?${qs}` : ''}`)
  },

  incidentStats: () => apiFetch<IncidentStats>('/sl-incidents/stats'),

  createIncident: (body: {
    staff_id?: string; incident_type?: string; date?: string; reason?: string; shift_id?: string
  }) => apiFetch<{ id: string }>('/sl-incidents', { method: 'POST', body: JSON.stringify(body) }),

  // compliance_checked=false also returns blocked candidates, with their reasons.
  replacementCandidates: (incidentId: string, opts?: { complianceChecked?: boolean; refresh?: boolean }) => {
    const q = new URLSearchParams({ incident_id: incidentId })
    if (opts?.complianceChecked === false) q.set('compliance_checked', 'false')
    if (opts?.refresh) q.set('refresh', 'true')
    return apiFetch<ReplacementCandidate[]>(`/replacement-candidates?${q.toString()}`)
  },

  incidentAiSuggestion: (incidentId: string) =>
    apiFetch<EmergencyAiSuggestion>(`/sl-incidents/${incidentId}/ai-suggestion`),

  createReplacementOffers: (incidentId: string, body: { staff_ids: string[]; note?: string }) =>
    apiFetch<ReplacementOffer[]>(`/sl-incidents/${incidentId}/offers`, {
      method: 'POST', body: JSON.stringify(body),
    }),

  replacementOffers: (incidentId: string) =>
    apiFetch<ReplacementOffer[]>(`/sl-incidents/${incidentId}/offers`),

  approveReplacementOffer: (offerId: string, note?: string) =>
    apiFetch<{ offer: ReplacementOffer; resolution_minutes: number; future_debt?: { quantity?: number } | null }>(
      `/replacement-offers/${offerId}/approve`, {
        method: 'POST', body: JSON.stringify({ note: note || null }),
      }),

  withdrawReplacementOffer: (offerId: string) =>
    apiFetch<ReplacementOffer>(`/replacement-offers/${offerId}/withdraw`, { method: 'PATCH' }),

  resolveIncident: (incidentId: string, body: {
    replacement_staff_id: string; auto?: boolean; note?: string
  }) => apiFetch<{ resolution_minutes: number; future_debt: { quantity: number } | null }>(
    `/sl-incidents/${incidentId}/resolve`, { method: 'POST', body: JSON.stringify(body) }),

  alerts: () => apiFetch<AlertItem[]>('/alerts'),

  futureDebt: () => apiFetch<FutureDebtRow[]>('/future-debt'),

  // ── Phase 3 · dashboard, ROI, compliance monitors ───────────────────────────
  dashboard: () => apiFetch<DashboardSummary>('/dashboard/summary'),

  /** Every KPI screen in one round trip - the strip renders three of them. */
  kpiOverview: (periodId?: string) =>
    apiFetch<KpiOverview>(`/kpi/overview${periodId ? `?period_id=${periodId}` : ''}`),

  roiSummary: () => apiFetch<RoiSummary>('/roi/summary'),
  roiSettings: () => apiFetch<RoiSettings>('/roi/settings'),
  saveRoiSettings: (patch: Partial<RoiSettings>) =>
    apiFetch<RoiSettings>('/roi/settings', { method: 'PUT', body: JSON.stringify(patch) }),

  thresholds: () => apiFetch<ThresholdMonitor[]>('/compliance/thresholds'),

  // ── Phase 3 · reports ───────────────────────────────────────────────────────
  reportSchedules: () => apiFetch<ReportSchedule[]>('/reports/schedules'),
  reportTypes: () => apiFetch<ReportType[]>('/reports/types'),
  eventTriggers: () => apiFetch<EventTrigger[]>('/reports/event-triggers'),
  regulatoryDocs: () => apiFetch<RegulatoryDoc[]>('/reports/regulatory-docs'),
  reports: () => apiFetch<ReportRow[]>('/reports'),
  generateReport: (reportType: string, periodId?: string) =>
    apiFetch<GeneratedReport>('/reports/generate', {
      method: 'POST', body: JSON.stringify({ report_type: reportType, period_id: periodId || undefined }),
    }),
  runReportSchedule: (scheduleId: string) =>
    apiFetch<GeneratedReport>(`/reports/schedules/${scheduleId}/run`, { method: 'POST' }),

  importLayouts: () => apiFetch<Array<{ layout: string }>>('/imports/layouts'),

  importRosterExcel: (file: File, mode: 'validate' | 'commit', opts?: {
    variant?: 'before' | 'after'; versionLabel?: string; replacePeriod?: boolean
  }) => {
    const form = new FormData()
    form.append('file', file)
    form.append('mode', mode)
    form.append('variant', opts?.variant || 'after')
    form.append('version_status', 'draft')
    form.append('replace_period', String(opts?.replacePeriod ?? true))
    if (opts?.versionLabel) form.append('version_label', opts.versionLabel)
    return apiFetch<ImportJob>('/imports/roster-excel', { method: 'POST', body: form })
  },

  // ── Phase 3 · staff app (always the caller's own records) ───────────────────
  mySummary: () => apiFetch<MySummary>('/me/summary'),
  myRoster: (days = 7, start?: string) => apiFetch<MyRoster>(`/me/roster?days=${days}${start ? `&start=${start}` : ''}`),
  myProfile: () => apiFetch<MyProfile>('/me/profile'),
  myTasks: (date?: string) => apiFetch<MyTask[]>(`/me/tasks${date ? `?date=${date}` : ''}`),
  setTaskStatus: (taskId: string, status: 'pending' | 'done') =>
    apiFetch<MyTask>(`/me/tasks/${taskId}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  myAttendance: () => apiFetch<MyAttendance>('/me/attendance'),
  clock: (eventType: 'clock_in' | 'clock_out') =>
    apiFetch<{ id: string; event_at: string }>('/me/attendance/clock', {
      method: 'POST', body: JSON.stringify({ event_type: eventType }),
    }),
  myNotifications: (unreadOnly = false) =>
    apiFetch<StaffNotification[]>(`/me/notifications${unreadOnly ? '?unread_only=true' : ''}`),
  markNotificationRead: (id: string) =>
    apiFetch<StaffNotification>(`/me/notifications/${id}/read`, { method: 'PATCH' }),
  /** Register this device's FCM token for push (spec SA.4b). Upserts on the
   *  token, so calling it on every launch does not duplicate the subscription. */
  registerPushDevice: (body: { token: string; platform?: string; user_agent?: string }) =>
    apiFetch<{ id: string; token: string }>('/me/push-subscriptions', {
      method: 'POST', body: JSON.stringify({ platform: 'web', ...body }),
    }),
  /** VAPID/Firebase public config + my subscription status (issue #19). */
  pushConfigStatus: () => apiFetch<PushConfigStatus>('/me/push-config'),
  /** Fiscal-year AL/DO used / pending / remaining (issue #19). */
  myLeaveBalance: () => apiFetch<MyLeaveBalance>('/me/leave-balance'),
  /** Cover offers addressed to me (issue #19 staff inbox). */
  myReplacementOffers: (status?: string) =>
    apiFetch<ReplacementOffer[]>(
      `/me/replacement-offers${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  /** Accept or decline a cover offer. Accepting is not being rostered - a
   *  manager still commits it (backend replacement_offers.respond). */
  respondReplacementOffer: (offerId: string, accept: boolean, note?: string) =>
    apiFetch<ReplacementOffer>(`/me/replacement-offers/${encodeURIComponent(offerId)}`, {
      method: 'PATCH', body: JSON.stringify({ accept, note: note || null }),
    }),

  // ── Phase 3 · staff AI analysis ─────────────────────────────────────────────
  staffAiAnalysis: (staffId: string) =>
    apiFetch<StaffAiAnalysis>(`/staff/${staffId}/ai-analysis`),
}

/** Download a generated report as CSV without leaving the page. */
export async function downloadReportCsv(reportType: string): Promise<void> {
  return downloadReportFile(reportType, 'csv')
}

/** Download an authenticated report in the backend's supported CSV／XLSX／PDF formats. */
export async function downloadReportFile(
  reportType: string,
  fmt: 'csv' | 'xlsx' | 'pdf',
  periodId?: string,
  signal?: AbortSignal,
): Promise<void> {
  const q = periodId ? `?period_id=${encodeURIComponent(periodId)}` : ''
  return downloadFile(`/reports/download/${encodeURIComponent(reportType)}.${fmt}${q}`, fmt, `${reportType}.${fmt}`, signal)
}

// Download the full workbook for the selected period.
export async function downloadNaacWorkbook(periodId: string, signal?: AbortSignal): Promise<void> {
  return downloadFile(`/exports/naac/tahduty.xlsx?period_id=${encodeURIComponent(periodId)}`, 'xlsx', 'NAAC-TAHDuty.xlsx', signal)
}

async function downloadFile(path: string, format: 'csv' | 'xlsx' | 'pdf', fallbackName: string, signal?: AbortSignal): Promise<void> {
  const { blob, filename } = await apiFetchForCredentials(path, { signal }, true, credentialsSnapshot(), async response => {
    const expectedType = {
      csv: 'text/csv', pdf: 'application/pdf',
      xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }[format]
    if (response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== expectedType) {
      throw new Error('The server did not return the requested report file.')
    }
    const blob = await response.blob()
    if (!blob.size) throw new Error('The server returned an empty report file.')
    if (format !== 'csv') {
      const header = new Uint8Array(await blob.slice(0, 5).arrayBuffer())
      const signature = format === 'xlsx' ? [0x50, 0x4b, 0x03, 0x04] : [0x25, 0x50, 0x44, 0x46, 0x2d]
      if (!signature.every((byte, index) => header[index] === byte)) {
        throw new Error('The server returned an invalid report file.')
      }
    }
    const name = response.headers.get('content-disposition')?.match(/filename="([^"\r\n]+)"/)?.[1]
    const filename = name && !/[\\/]/.test(name) ? name : fallbackName
    return { blob, filename }
  })
  signal?.throwIfAborted()
  const url = URL.createObjectURL(blob)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    anchor.click()
  } finally {
    URL.revokeObjectURL(url)
  }
}

// Enqueue a solve and wait for the resulting options.
export async function optimizeAndPoll(
  periodId: string,
  opts: {
    onStatus?: (s: string) => void
    intervalMs?: number
    timeoutMs?: number
    sourceVersionId?: string
    signal?: AbortSignal
    resumeKey?: string
  } = {},
): Promise<RosterOption[]> {
  const { onStatus, intervalMs = 2000, timeoutMs = 720_000, sourceVersionId, signal, resumeKey } = opts
  const storage = resumeKey ? window.sessionStorage : null
  const key = `roster-job:${resumeKey}:${periodId}`
  const pending = storage?.getItem(key)
  const jobId = pending || (await api.optimizeRoster({ period_id: periodId, source_version_id: sourceVersionId })).job_id
  if (typeof jobId !== 'string' || !/^[a-zA-Z0-9-]+$/.test(jobId)) {
    storage?.removeItem(key)
    throw new Error('Missing generation reference. Refresh the roster.')
  }
  storage?.setItem(key, jobId)
  signal?.throwIfAborted()
  onStatus?.('pending')
  const deadline = Date.now() + timeoutMs
  let transientFails = 0
  for (;;) {
    await new Promise((r) => setTimeout(r, intervalMs))
    signal?.throwIfAborted()
    let job: JobView
    try {
      job = await api.job(jobId)
      transientFails = 0
    } catch (e) {
      // tolerate a few transient poll failures (network blip) before giving up
      if (++transientFails >= 3) {
        if (e instanceof Error && e.message === 'optimization job not found') storage?.removeItem(key)
        throw e
      }
      continue
    }
    signal?.throwIfAborted()
    if (job?.id !== jobId || (job.period_id && job.period_id !== periodId)) {
      storage?.removeItem(key)
      throw new Error('Unexpected generation response.')
    }
    onStatus?.(job.status)
    if (job.status === 'completed') {
      storage?.removeItem(key)
      const options = job.result_json?.roster_options
      if (!Array.isArray(options) || !options.length || options.some(o => !o?.kpi || !o.plan_mode || !Array.isArray(o.infeasible_reasons))) {
        throw new Error('No roster options returned. Refresh the roster.')
      }
      const result = job.result_json
      if (result?.source_version_id) {
        const versions = await api.rosterVersions(periodId)
        signal?.throwIfAborted()
        const source = versions.find(v => v.version_type === 'manual')
        if (source?.id !== result.source_version_id || !result.source_revision ||
            source.content_updated_at !== result.source_revision || source.status === 'archived' ||
            options.some(o => o.roster_version_id && !versions.some(v =>
              v.id === o.roster_version_id && v.status === 'draft' && v.version_type === o.plan_mode))) {
          throw new Error('This roster changed. Refresh and generate new options.')
        }
      }
      return options
    }
    if (job.status === 'failed') {
      storage?.removeItem(key)
      throw new Error((job.error_json as { message?: string } | null)?.message || 'optimization failed')
    }
    if (Date.now() > deadline) {
      storage?.removeItem(key)
      throw new Error('Generation is taking longer than expected. Refresh the roster to check saved drafts.')
    }
  }
}
