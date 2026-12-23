'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { useAuth } from '@/components/layout/AuthContext'
import { api } from '@/lib/api'
import { reviewNotes } from '@/lib/naac-review'
import { modelName, providerLabel } from '@/lib/ai-model'
import type { AiStatus, ComplianceQaAnswer, PeriodOut, Unit, VersionOut } from '@/lib/apiTypes'

const PINK = '#E8187A'

const VERDICT_STYLE: Record<string, string> = {
  compliant: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  not_compliant: 'border-rose-200 bg-rose-50 text-rose-700',
  no_data: 'border-gray-200 bg-gray-50 text-gray-600',
  unsupported: 'border-amber-200 bg-amber-50 text-amber-800',
  needs_detail: 'border-sky-200 bg-sky-50 text-sky-700',
}

function valueSummary(value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (Array.isArray(value)) return `${value.length} item${value.length === 1 ? '' : 's'}`
  if (typeof value === 'object') return `${Object.keys(value as Record<string, unknown>).length} fields`
  return String(value)
}

export default function ComplianceQaPanel({ isZH, date: initialDate, rosterVersionId: initialVersion, initialQuestion = '', initialRule }: {
  isZH: boolean
  date: string
  rosterVersionId: string
  initialQuestion?: string
  initialRule?: string
}) {
  const { user } = useAuth()
  const scope = user ? `${user.userId}:${user.facilityId ?? ''}:${user.role ?? ''}` : ''
  const [status, setStatus] = useState<AiStatus | null>(null)
  const [statusFailed, setStatusFailed] = useState(false)
  const [rosters, setRosters] = useState<{ version: VersionOut; period: PeriodOut }[]>([])
  const [rosterError, setRosterError] = useState(false)
  const [rosterVersionId, setRosterVersionId] = useState(initialVersion)
  const [selectedDate, setDate] = useState<string | null>(null)
  const period = rosters.find(row => row.version.id === rosterVersionId)?.period
  const date = selectedDate ?? (initialDate || period?.period_start || '')
  const modelAvailable = status?.bedrock_enabled === true || status?.providers?.includes('vertex') === true
  const configuredModel = modelName(status?.model_id)
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<ComplianceQaAnswer | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [explain, setExplain] = useState(false)
  const [check, setCheck] = useState('')
  const [units, setUnits] = useState<Unit[]>([])
  const [unitId, setUnitId] = useState('')
  const context = JSON.stringify([scope, date, rosterVersionId, unitId, check, explain, isZH])
  const activeContext = useRef(context)
  activeContext.current = context
  const requests = useRef(0)

  useEffect(() => {
    setStatus(null); setStatusFailed(false); setUnits([]); setUnitId(''); setQuestion(''); setCheck('')
    setRosters([]); setRosterError(false); setExplain(false)
    if (!scope) return
    let live = true
    api.aiStatus().then(value => { if (live) setStatus(value) }).catch(() => { if (live) setStatusFailed(true) })
    Promise.all([api.rosterPeriods(), api.rosterVersions()]).then(([periods, versions]) => {
      if (!live) return
      const byId = new Map(periods.map(p => [p.id, p]))
      setRosters(versions.flatMap(version => {
        const period = byId.get(version.period_id || '')
        return period ? [{ version, period }] : []
      }))
    }).catch(() => { if (live) setRosterError(true) })
    api.units().then(value => { if (live) setUnits(value) }).catch(() => { if (live) setUnits([]) })
    return () => { live = false }
  }, [scope])

  useEffect(() => {
    setDate(null)
    setRosterVersionId(initialVersion)
  }, [initialDate, initialVersion])

  useEffect(() => {
    requests.current += 1
    setAnswer(null); setError(''); setBusy(false)
  }, [context])

  useEffect(() => () => { requests.current += 1 }, [])

  useEffect(() => {
    if (initialQuestion) setQuestion(initialQuestion)
  }, [initialQuestion])

  const prompts = [
    ['staffing_ratio', isZH ? `我哋喺${date}嘅人手比例合規嗎？` : `Does staffing meet every ratio on ${date}?`],
    ['breach_minutes', isZH ? `我哋喺${date}有幾多分鐘違反人手要求？` : `How many breach minutes are there on ${date}?`],
    ['thresholds', isZH ? '現時有冇員工證書即將到期？' : 'Are any staff certificates expiring?'],
    ['roster_validation', isZH ? '目前選擇嘅更表有冇違反硬性規則？' : 'Does the selected roster have any hard violations?'],
  ]
  const invalidDate = !date || !!period && (date < period.period_start || date > period.period_end)
  const canAsk = (intent: string) => !!scope && !busy && (intent === 'thresholds' || (!!period && !invalidDate))

  const notes = reviewNotes(answer?.facts.naac_review, isZH)
  const factRows = useMemo<[string, unknown][]>(() => {
    if (!answer) return []
    const { ratio_pending, nursing_coverage, staffing_scope, facility_residents } = answer.facts
    if (!ratio_pending && staffing_scope !== 'nursing') return Object.entries(answer.facts).filter(([key]) => key !== 'naac_review')
    const rows: [string, unknown][] = [[isZH ? '日期' : 'Date', answer.facts.date]]
    if (typeof facility_residents === 'number') {
      rows.push([isZH ? '院舍資料所列住客人數' : 'Residents in facility profile', facility_residents])
    }
    if (typeof answer.facts.total_breach_minutes === 'number') {
      rows.push([isZH ? '已核實時段的違規分鐘' : 'Breach minutes in checked windows', answer.facts.total_breach_minutes])
    }
    if (nursing_coverage) {
      const { nursing_staff, gap_minutes, gaps } = nursing_coverage
      rows.push([isZH ? '全日護士及保健員人數' : 'Nurses and health workers across the day', nursing_staff])
      rows.push([isZH ? '護理人手不足分鐘' : 'Nursing gap (minutes)', gap_minutes])
      const time = (m: number) => Math.floor(m / 60) + ':' + String(m % 60).padStart(2, '0')
      if (gaps.length) rows.push([isZH ? '人手不足時段' : 'Nursing gaps', gaps.map(([start, end]) => time(start) + '-' + time(end)).join(', ')])
    }
    return rows
  }, [answer, isZH])
  const verdictLabel = (value: string) => {
    if (answer?.facts.staffing_scope === 'nursing') {
      if (value === 'compliant') return isZH ? '護理部人手達標' : 'Nursing minimum met'
      if (value === 'not_compliant') return isZH ? '護理部人手不足' : 'Nursing coverage gap'
      if (value === 'no_data') return isZH ? '護理部人手待核實' : 'Nursing coverage unverified'
    }
    if (value === 'no_data' && answer?.facts.ratio_pending) return isZH ? '人手比例待確認' : 'Staffing ratio pending'
    if (answer?.intent === 'roster_validation' && value === 'compliant') {
      return isZH ? '未發現硬性違規' : 'No hard violations found'
    }
    const zh: Record<string, string> = { compliant: '合規', not_compliant: '不合規', no_data: '未有資料', unsupported: '暫不支援', needs_detail: '需要更多資料' }
    const en: Record<string, string> = { compliant: 'Compliant', not_compliant: 'Not compliant', no_data: 'No data', unsupported: 'Unsupported', needs_detail: 'Needs detail' }
    return (isZH ? zh : en)[value] || value
  }

  async function submit(nextQuestion?: string, intent = check) {
    const text = (nextQuestion ?? question).trim()
    if (!canAsk(intent) || !text) return
    const request = ++requests.current
    const current = () => request === requests.current && context === activeContext.current
    setQuestion(text)
    setBusy(true)
    setError('')
    setAnswer(null)
    try {
      const result = await api.complianceQa({
        question: text,
        date: intent === 'thresholds' ? undefined : date,
        roster_version_id: intent === 'thresholds' ? undefined : rosterVersionId,
        explain: modelAvailable && explain,
        intent: intent || undefined,
        unit_id: unitId || undefined,
      })
      if (current()) setAnswer(result)
    } catch (e) {
      if (current()) setError(e instanceof Error ? e.message : 'Could not answer this question')
    } finally {
      if (current()) setBusy(false)
    }
  }

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(330px,.85fr)]">
      <section className="rounded-2xl border border-gray-200 bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-gray-900">{isZH ? '問Emma合規問題' : 'Ask Emma about compliance'}</h2>
            <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-gray-500">
              {isZH ? '規則引擎先決定結論；AI只會把同一份證據解釋成自然語言，不會自行修改合規結果。' : 'The rules engine decides the verdict first. AI may explain the same evidence, but cannot change the compliance result.'}
            </p>
          </div>
          <span className="rounded-full border border-gray-200 bg-gray-50 px-2.5 py-1 text-[9px] font-semibold text-gray-600">
            {statusFailed ? (isZH ? '無法取得 AI 狀態' : 'AI status unavailable')
              : !status ? (isZH ? '檢查 AI 設定中' : 'Checking AI settings')
              : modelAvailable ? (isZH ? `已設定 ${configuredModel}` : `${configuredModel} configured`)
              : (isZH ? '只用規則檢查' : 'Rules only')}
          </span>
        </div>

        <div className="mt-4 grid gap-3 text-xs sm:grid-cols-[1fr_auto]">
          <label className="grid min-w-0 gap-1">
            {isZH ? '更表版本' : 'Roster version'}
            <select className="min-w-0 rounded-lg border border-gray-200 p-2" value={rosterVersionId}
              onChange={event => {
                const next = rosters.find(row => row.version.id === event.target.value)
                setRosterVersionId(event.target.value)
                setDate(next?.period.period_start || initialDate)
                setQuestion('')
              }}>
              <option value="">{isZH ? '未選擇更表' : 'No roster selected'}</option>
              {rosterVersionId && !period && <option value={rosterVersionId}>{isZH ? '未能核實版本' : 'Version unverified'}</option>}
              {rosters.map(({ period, version }) => (
                <option key={version.id} value={version.id}>
                  {period.period_start} / {period.period_end} · {version.label || version.version_type} · {version.status}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1">
            {isZH ? '檢查日期' : 'Check date'}
            <input type="date" className="rounded-lg border border-gray-200 p-2" value={date}
              min={period?.period_start} max={period?.period_end} onChange={event => {
                setDate(event.target.value)
                if (question === initialQuestion || prompts.some(([, text]) => text === question)) setQuestion('')
              }} />
          </label>
        </div>
        {rosterError && <p role="alert" className="mt-2 text-xs text-rose-700">{isZH ? '未能載入更表，請重新整理。' : 'Could not load rosters. Please refresh.'}</p>}
        {!period && !rosterError && <p className="mt-2 text-xs text-gray-600">{isZH ? '請先選擇更表版本，或選擇證書提示。' : 'Select a roster version or choose Certificate thresholds.'}</p>}
        {period && invalidDate && <p role="alert" className="mt-2 text-xs text-rose-700">{isZH ? '請選擇更期內的日期。' : 'Select a date within the roster period.'}</p>}
        {period && initialRule && rosterVersionId === initialVersion && selectedDate === null && (
          <p className="mt-2 text-xs text-sky-800">{isZH ? '更表規則' : 'Roster rule'} · {initialRule}</p>
        )}
        <div className="mt-4 flex flex-wrap gap-2">
          {prompts.filter(([intent]) => !check || check === intent).map(([intent, prompt]) => (
            <button key={intent} onClick={() => submit(prompt, intent)} disabled={!canAsk(intent)} className="rounded-full border border-pink-100 bg-pink-50 px-3 py-1.5 text-[10px] font-medium text-pink-700 hover:border-pink-200 disabled:opacity-50">
              {prompt}
            </button>
          ))}
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3 text-xs">
          <select value={check} onChange={(e) => setCheck(e.target.value)}
            aria-label={isZH ? '檢查類型' : 'Compliance check'}
            className="rounded-lg border border-gray-200 p-2">
            <option value="">{isZH ? '從問題識別' : 'Detect from question'}</option>
            <option value="staffing_ratio">{isZH ? '人手比例' : 'Staffing ratio'}</option>
            <option value="breach_minutes">{isZH ? '違規分鐘' : 'Breach minutes'}</option>
            <option value="thresholds">{isZH ? '證書提示' : 'Certificate thresholds'}</option>
            <option value="roster_validation">{isZH ? '更表驗證' : 'Roster validation'}</option>
          </select>
          <select value={unitId} onChange={(e) => setUnitId(e.target.value)}
            aria-label={isZH ? '樓層或單位' : 'Floor or unit'}
            className="rounded-lg border border-gray-200 p-2">
            <option value="">{isZH ? '全院或從問題識別' : 'Whole facility or detect from question'}</option>
            {units.map((unit) => <option key={unit.id} value={unit.id}>{unit.name}</option>)}
          </select>
          <label className="flex items-center gap-2">
            <input type="checkbox" disabled={!modelAvailable} checked={modelAvailable && explain} onChange={(e) => setExplain(e.target.checked)} />
            {isZH ? `使用 ${configuredModel} 解釋` : `Use ${configuredModel} explanation`}
          </label>
        </div>
        <label className="mt-4 block text-[10px] font-semibold text-gray-600">
          {isZH ? '問題' : 'Question'}
          <textarea value={question} onChange={(e) => {
            requests.current += 1
            setQuestion(e.target.value); setAnswer(null); setBusy(false)
          }} maxLength={1000} rows={5}
            placeholder={isZH ? '今日A更護士人手比例是否合規？' : 'Does today’s A shift meet the nursing ratio?'}
            className="mt-2 w-full resize-y rounded-xl border border-gray-200 bg-white p-3 text-sm leading-relaxed text-gray-900 outline-none focus:border-pink-300 focus:ring-2 focus:ring-pink-100" />
        </label>
        <div className="mt-3 flex items-center justify-between gap-3">
          <p className="text-[10px] text-gray-400">{isZH ? `日期：${date || '未選'} · 更表版本：${rosterVersionId ? '已選' : '未選'}` : `Date: ${date || 'not selected'} · Roster version: ${rosterVersionId ? 'selected' : 'not selected'}`}</p>
          <button onClick={() => submit()} disabled={!canAsk(check) || !question.trim()} className="rounded-xl px-5 py-2.5 text-xs font-bold text-white disabled:cursor-not-allowed disabled:opacity-40" style={{ background: PINK }}>
            {busy ? (isZH ? '核對證據中…' : 'Checking evidence…') : (isZH ? '提交問題' : 'Ask question')}
          </button>
        </div>
        {error && <div className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700">{error}</div>}
      </section>

      <section className="min-h-[360px] rounded-2xl border border-gray-200 bg-slate-950 p-5 text-white">
        {!answer ? (
          <div className="flex h-full min-h-[320px] flex-col justify-between">
            <div>
              <div className="text-xs font-bold text-white">{isZH ? '回答及證據' : 'Answer and evidence'}</div>
              <p className="mt-3 text-xs leading-relaxed text-slate-400">{isZH ? '選擇上面的例子或輸入問題。系統只會回答已支援的四類檢查：人手比例、違規分鐘、證書提示及更表驗證。' : 'Choose an example or type a question. The current supported checks are staffing ratio, breach minutes, certificate thresholds and roster validation.'}</p>
            </div>
            <div className="rounded-xl border border-white/10 bg-white/5 p-3 text-[10px] leading-relaxed text-slate-400">
              {isZH ? '如果問題超出範圍，系統會顯示「暫不支援」，而不是猜答案。' : 'Out-of-scope questions return Unsupported instead of a guessed answer.'}
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className={`rounded-full border px-2.5 py-1 text-[10px] font-bold ${VERDICT_STYLE[answer.verdict] || VERDICT_STYLE.no_data}`}>{verdictLabel(answer.verdict)}</span>
              <span className="text-[9px] text-slate-400">{answer.intent}</span>
            </div>
            <p className="text-sm leading-7 text-white">{answer.answer}</p>
            {notes.length > 0 && (
              <div className="rounded-xl bg-amber-400/10 p-3 text-xs leading-5 text-amber-100">
                {notes.map(note => <p key={note}>{note}</p>)}
              </div>
            )}
            {explain && !answer.explained && !answer.facts.ratio_pending && !answer.facts.staffing_scope && (answer.verdict === 'compliant' || answer.verdict === 'not_compliant') && (
              <div className="rounded-xl border border-amber-400/25 bg-amber-400/10 p-3 text-[10px] leading-relaxed text-amber-200">
                {isZH ? 'AI解釋現時不可用或被安全檢查拒絕；以上答案直接來自deterministic evidence。' : 'AI wording was unavailable or rejected by a safety check. The answer above comes directly from deterministic evidence.'}
              </div>
            )}
            {!!answer.missing.length && <div className="rounded-xl border border-sky-400/20 bg-sky-400/10 p-3 text-[10px] text-sky-200">{isZH ? '尚欠資料：' : 'Missing: '}{answer.missing.join(', ')}</div>}
            <div>
              <div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-slate-400">{isZH ? '證據摘要' : 'Evidence summary'}</div>
              <div className="grid grid-cols-2 gap-2">
                {factRows.map(([key, value]) => (
                  <div key={key} className="rounded-lg border border-white/10 bg-white/5 p-2.5">
                    <div className="break-words text-[10px] text-slate-400">{key}</div>
                    <div className="mt-1 break-words text-[11px] font-semibold text-white">{valueSummary(value)}</div>
                  </div>
                ))}
                {!factRows.length && <div className="col-span-2 text-[10px] text-slate-500">-</div>}
              </div>
            </div>
            <div className="border-t border-white/10 pt-3 text-[9px] text-slate-400">
              {answer.explained && !answer.degraded
                ? providerLabel(answer.provider, answer.metrics?.model_id)
                : (isZH ? '只用規則檢查' : 'Rules only')}
            </div>
          </div>
        )}
      </section>
    </div>
  )
}
