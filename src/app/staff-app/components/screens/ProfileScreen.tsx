'use client'

import { useEffect, useState, type FormEvent } from 'react'
import { api, apiFetch } from '@/lib/api'
import { hkDatePlusDays } from '@/lib/hkDate'
import type { LeaveRequest, MyLeaveBalance, MyProfile } from '@/lib/apiTypes'
import { useLang } from '@/components/layout/LanguageContext'
import { useAuth, roleLabel } from '@/components/layout/AuthContext'
import { ChangePasswordForm } from '@/components/account/ChangePasswordForm'

function certTone(daysLeft: number | null | undefined) {
  if (daysLeft === null || daysLeft === undefined) return 'border-gray-200 bg-gray-50 text-gray-500'
  if (daysLeft < 0) return 'border-rose-200 bg-rose-50 text-rose-600'
  if (daysLeft <= 90) return 'border-amber-200 bg-amber-50 text-amber-700'
  return 'border-[#f3c7cf] bg-[#fdecef] text-[#e87a8e]'
}

// Language + sign-out, rendered on the "Me" tab as well as in the header menu.
// The header is one tap from anywhere, but a phone user looking for either of
// these looks under their profile first, so both places carry them.
function SettingsCard() {
  const { lang, setLang, t } = useLang()
  const { user, signOut } = useAuth()
  const isZH = lang === 'zh'

  return (
    <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
      <h4 className="text-sm font-semibold text-gray-900">{t('sa_settings')}</h4>

      <div className="mt-3 flex items-center justify-between rounded-xl bg-gray-50 px-3 py-3">
        <p className="text-sm font-medium text-gray-800">{t('sa_language')}</p>
        <div className="flex overflow-hidden rounded-lg border border-gray-200 bg-white">
          {(['en', 'zh'] as const).map((code) => (
            <button
              key={code}
              type="button"
              onClick={() => setLang(code)}
              aria-pressed={lang === code}
              className="px-3 py-1.5 text-xs font-semibold transition-colors"
              style={{
                background: lang === code ? '#fdecef' : '#fff',
                color: lang === code ? '#e87a8e' : '#6b7280',
              }}
            >
              {code === 'en' ? 'English' : '中文'}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 rounded-xl bg-gray-50 px-3 py-3">
        <p className="text-xs text-gray-400">{t('sa_signed_in_as')}</p>
        <p className="truncate text-sm font-medium text-gray-800">{user?.email ?? '-'}</p>
        {(user?.facilityName || user?.role) && (
          <p className="mt-0.5 truncate text-xs text-gray-500">
            {user?.facilityName}
            {user?.role ? ` · ${roleLabel(user.role, isZH)}` : ''}
          </p>
        )}
      </div>

      <div className="mt-3 rounded-xl bg-gray-50 px-3 py-3">
        <p className="mb-3 text-sm font-medium text-gray-800">
          {isZH ? '更改密碼' : 'Change password'}
        </p>
        <ChangePasswordForm />
      </div>

      <button
        type="button"
        onClick={signOut}
        className="mt-3 w-full rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-semibold text-rose-600 transition hover:bg-rose-100"
      >
        {t('sa_sign_out')}
      </button>
    </div>
  )
}

interface DutyWindow {
  status: 'open' | 'scheduled' | 'expired' | 'closed'
  target_start: string | null
  target_end: string | null
}

// Staff self-service request entry. The backend create endpoint and the
// manager Approval Centre already existed; this form is the missing link
// that actually calls api.createLeaveRequest. Annual leave is not gated by
// the duty window; day-off requests are, and the server re-checks the
// window on submit, so a stale "open" here cannot bypass it.
function NewRequestForm({ onSubmitted }: { onSubmitted: () => void }) {
  const { t } = useLang()
  const [open, setOpen] = useState(false)
  const [type, setType] = useState<'AL' | 'DO' | 'SL'>('AL')
  const [from, setFrom] = useState(() => hkDatePlusDays(7))
  const [to, setTo] = useState(() => hkDatePlusDays(7))
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [windowState, setWindowState] = useState<DutyWindow | null>(null)

  useEffect(() => {
    if (!open || windowState) return
    let active = true
    apiFetch<DutyWindow>('/request-windows/duty')
      .then((value) => { if (active) setWindowState(value) })
      .catch(() => { if (active) setWindowState({ status: 'closed', target_start: null, target_end: null }) })
    return () => { active = false }
  }, [open, windowState])

  const doOpen = windowState?.status === 'open'

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setError('')
    setMessage('')
    if (!from || !to || to < from) {
      setError(t('sa_req_bad_dates'))
      return
    }
    setBusy(true)
    try {
      await api.createLeaveRequest({
        leave_type: type,
        date_start: from,
        date_end: to,
        reason: reason.trim() || undefined,
      })
      setMessage(t('sa_req_submitted'))
      setReason('')
      setOpen(false)
      onSubmitted()
    } catch (e) {
      // Keep the draft so the staff member can fix and resubmit.
      setError(e instanceof Error ? e.message : t('sa_req_failed'))
    } finally {
      setBusy(false)
    }
  }

  if (!open) {
    return (
      <div className="mt-3">
        {message && <p role="status" className="mb-2 text-xs text-emerald-600">{message}</p>}
        <button
          type="button"
          onClick={() => { setMessage(''); setOpen(true) }}
          className="w-full rounded-xl bg-[#e87a8e] px-4 py-3 text-sm font-semibold text-white transition hover:opacity-90"
        >
          + {t('sa_new_request')}
        </button>
      </div>
    )
  }

  const inputCls = 'mt-1 w-full rounded-lg border border-gray-200 bg-white p-2 text-sm text-gray-800'
  return (
    <form onSubmit={submit} className="mt-3 space-y-3 rounded-xl bg-gray-50 p-3">
      <label className="block text-xs text-gray-500">
        {t('sa_req_type')}
        <select
          value={type}
          onChange={(e) => setType(e.target.value as 'AL' | 'DO' | 'SL')}
          className={inputCls}
        >
          <option value="AL">{t('sa_req_al')}</option>
          <option value="DO" disabled={!doOpen}>{t('sa_req_do')}</option>
          <option value="SL">{t('sa_req_sl')}</option>
        </select>
      </label>
      <p className="text-xs text-gray-400">
        {doOpen
          ? `${t('sa_req_do_open')}${windowState?.target_start ?? ''} – ${windowState?.target_end ?? ''}`
          : t('sa_req_do_closed')}
      </p>
      <div className="grid grid-cols-2 gap-2">
        <label className="block text-xs text-gray-500">
          {t('sa_req_from')}
          <input type="date" required value={from} onChange={(e) => setFrom(e.target.value)} className={inputCls} />
        </label>
        <label className="block text-xs text-gray-500">
          {t('sa_req_to')}
          <input type="date" required value={to} min={from} onChange={(e) => setTo(e.target.value)} className={inputCls} />
        </label>
      </div>
      <label className="block text-xs text-gray-500">
        {t('sa_req_reason')}
        <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} className={inputCls} />
      </label>
      {error && <p role="alert" className="rounded-lg bg-rose-50 p-2 text-xs text-rose-700">{error}</p>}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy}
          className="flex-1 rounded-xl bg-[#e87a8e] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-40"
        >
          {busy ? t('sa_req_submitting') : t('sa_req_submit')}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => setOpen(false)}
          className="rounded-xl border border-gray-200 bg-white px-4 py-2.5 text-sm font-medium text-gray-600"
        >
          {t('sa_req_cancel')}
        </button>
      </div>
    </form>
  )
}

// Fiscal-year AL/DO balance (issue #19). Entitlement is configured by the
// home/deployment; when it is not, the backend returns null and this card
// says so instead of showing an invented remaining figure.
function BalanceCard() {
  const { t } = useLang()
  const [balance, setBalance] = useState<MyLeaveBalance | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    api.myLeaveBalance()
      .then((value) => { if (active) setBalance(value) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])

  if (failed) {
    return (
      <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
        <h4 className="text-sm font-semibold text-gray-900">{t('sa_balance_title')}</h4>
        <p className="mt-2 text-xs text-gray-400">{t('sa_balance_failed')}</p>
      </div>
    )
  }
  if (!balance) return null

  const lines = [balance.balances.AL, balance.balances.DO]
  const unconfigured = lines.some((line) => line.entitlement === null)
  return (
    <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
      <h4 className="text-sm font-semibold text-gray-900">{t('sa_balance_title')}</h4>
      <p className="mt-1 text-xs text-gray-400">
        {t('sa_balance_fy')}: {balance.fiscal_year_start} – {balance.fiscal_year_end}
      </p>
      <div className="mt-3 grid grid-cols-2 gap-3">
        {lines.map((line) => (
          <div key={line.leave_type} className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-sm font-semibold text-gray-900">
              {line.leave_type === 'AL' ? t('sa_req_al') : t('sa_req_do')}
            </p>
            <dl className="mt-2 space-y-1 text-xs text-gray-600">
              <div className="flex justify-between">
                <dt>{t('sa_balance_entitlement')}</dt>
                <dd className="font-medium">{line.entitlement ?? '—'}</dd>
              </div>
              <div className="flex justify-between">
                <dt>{t('sa_balance_used')}</dt>
                <dd className="font-medium">{line.used}</dd>
              </div>
              <div className="flex justify-between">
                <dt>{t('sa_balance_pending')}</dt>
                <dd className="font-medium">{line.pending}</dd>
              </div>
              <div className="flex justify-between border-t border-gray-200 pt-1">
                <dt>{t('sa_balance_remaining')}</dt>
                <dd className="font-semibold text-[#e87a8e]">{line.remaining ?? '—'}</dd>
              </div>
            </dl>
          </div>
        ))}
      </div>
      {unconfigured && (
        <p className="mt-2 text-xs text-amber-600">{t('sa_balance_unconfigured')}</p>
      )}
    </div>
  )
}

export default function ProfileScreen() {
  const { t } = useLang()
  const [profile, setProfile] = useState<MyProfile | null>(null)
  const [leave, setLeave] = useState<LeaveRequest[]>([])
  const [error, setError] = useState('')

  useEffect(() => {
    api.myProfile().then(setProfile)
      .catch((e) => setError(e instanceof Error ? e.message : t('sa_profile_error')))
    api.leaveRequests().then(setLeave).catch(() => {})
  }, [t])

  // The settings card rides along on both failure paths on purpose: a profile
  // that will not load is one of the likeliest reasons to want to sign out.
  if (error) {
    return (
      <div className="space-y-4">
        <div className="rounded-2xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">{error}</div>
        <SettingsCard />
      </div>
    )
  }
  if (!profile) {
    return (
      <div className="space-y-4">
        <div className="rounded-2xl bg-white p-6 text-center text-sm text-gray-400">{t('sa_loading')}</div>
        <SettingsCard />
      </div>
    )
  }

  const initial = (profile.name || profile.name_en || '?').slice(0, 1)

  return (
    <div className="space-y-4">
      <div className="rounded-3xl border border-gray-200 bg-white p-5 shadow-sm">
        <div className="flex items-center gap-4">
          <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[#e87a8e] text-2xl font-bold text-white">
            {initial}
          </div>
          <div>
            <h3 className="text-lg font-semibold text-gray-900">{profile.name}</h3>
            <p className="text-sm text-gray-500">
              {[profile.rank, profile.unit_name, profile.employment_type].filter(Boolean).join(' · ')}
            </p>
            <div className="mt-1 flex gap-1.5">
              {profile.is_mentor && (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-600">{t('sa_mentor')}</span>
              )}
              {profile.is_audited_for_medication && (
                <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-medium text-blue-600">{t('sa_med_audited')}</span>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
        <h4 className="text-sm font-semibold text-gray-900">{t('sa_my_details')}</h4>
        <div className="mt-3 space-y-3">
          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-xs text-gray-400">{t('sa_name_en')}</p>
            <p className="text-sm font-medium text-gray-800">{profile.name_en ?? '-'}</p>
          </div>

          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-xs text-gray-400">{t('sa_unit')}</p>
            <p className="text-sm font-medium text-gray-800">{profile.unit_name ?? '-'}</p>
          </div>

          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-xs text-gray-400">{t('sa_cycle_scheduled')}</p>
            <p className="text-sm font-medium text-gray-800">
              {profile.hours.scheduled_hours} / {profile.hours.contracted_hours} {t('sa_hours_unit')}
            </p>
          </div>

          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <div className="mb-2 flex items-center justify-between">
              <p className="text-xs text-gray-400">{t('sa_hours_pct')}</p>
              <p className="text-xs font-semibold text-[#e87a8e]">{profile.hours.pct}%</p>
            </div>
            <div className="h-2.5 w-full overflow-hidden rounded-full bg-gray-200">
              <div className="h-full rounded-full bg-[#e87a8e]"
                style={{ width: `${Math.min(profile.hours.pct, 100)}%` }} />
            </div>
          </div>

          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-xs text-gray-400">{t('sa_month_actual')}</p>
            <p className="text-sm font-medium text-gray-800">
              {profile.attendance_month.worked_hours}h · {profile.attendance_month.days_worked} {t('sa_days_unit')}
            </p>
          </div>

          <div className="rounded-xl bg-gray-50 px-3 py-3">
            <p className="text-xs text-gray-400">{t('sa_certs')}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {profile.certificates.length === 0 && <span className="text-xs text-gray-400">{t('sa_no_certs')}</span>}
              {profile.certificates.map((c) => (
                <span key={c.cert_type}
                  className={`rounded-full border px-2.5 py-1 text-xs font-medium ${certTone(c.days_left)}`}>
                  {c.cert_type}
                  {c.days_left !== null && c.days_left !== undefined && (
                    <span className="ml-1 opacity-70">
                      {c.days_left < 0 ? `${t('sa_expired')} ${-c.days_left}d` : `${c.days_left}d`}
                    </span>
                  )}
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>

      <BalanceCard />

      <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
        <h4 className="text-sm font-semibold text-gray-900">{t('sa_my_requests')}</h4>
        <NewRequestForm onSubmitted={() => { api.leaveRequests().then(setLeave).catch(() => {}) }} />
        {leave.length === 0 ? (
          <p className="mt-2 text-xs text-gray-400">{t('sa_no_requests')}</p>
        ) : (
          <div className="mt-2 space-y-2">
            {leave.slice(0, 6).map((r) => (
              <div key={r.id} className="flex items-center justify-between border-b border-gray-50 py-2 text-xs last:border-0">
                <div>
                  <p className="font-medium text-gray-800">{r.leave_type}</p>
                  <p className="text-gray-400">
                    {r.date_start}{r.date_end !== r.date_start ? ` – ${r.date_end}` : ''}
                  </p>
                </div>
                <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                  r.status === 'approved' ? 'bg-emerald-50 text-emerald-600'
                    : r.status === 'rejected' ? 'bg-rose-50 text-rose-600'
                    : 'bg-blue-50 text-blue-600'
                }`}>
                  {r.status === 'approved' ? t('sa_status_approved')
                    : r.status === 'rejected' ? t('sa_status_rejected')
                    : t('sa_status_pending')}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <SettingsCard />
    </div>
  )
}
