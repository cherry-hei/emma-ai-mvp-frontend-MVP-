"use client"

import { useMemo, useState } from 'react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useLang } from '@/components/layout/LanguageContext'
import { api } from '@/lib/api'
import { bulkAssignError, expandBulkDates } from '@/lib/bulk-roster'
import type { BulkAssignResult, ShiftDef, StaffLite } from '@/lib/apiTypes'

const PINK = '#E8187A'
const WEEKDAYS_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const WEEKDAYS_ZH = ['一', '二', '三', '四', '五', '六', '日']

export interface BatchCreateShiftModalProps {
  open: boolean
  onClose: () => void
  /** Manual draft version the cells are written into. */
  rosterVersionId: string
  staff: StaffLite[]
  shiftDefs: ShiftDef[]
  /** Period bounds (YYYY-MM-DD); the date range defaults to the whole period. */
  periodStart: string
  periodEnd: string
  onBatchCreated: (result: BulkAssignResult) => void
}

/**
 * Bulk rostering: one shift type x selected staff x date range (filtered by
 * weekday), written through POST /shifts/bulk-assign. Existing cells are
 * skipped and reported unless overwrite is ticked.
 */
export function BatchCreateShiftModal({
  open, onClose, rosterVersionId, staff, shiftDefs,
  periodStart, periodEnd, onBatchCreated,
}: BatchCreateShiftModalProps) {
  const { lang } = useLang()
  const isZH = lang === 'zh'

  const L = {
    title: isZH ? '批量排更' : 'Batch Assign Shifts',
    subtitle: isZH ? '為多名員工在日期範圍內快速排更' : 'Assign one shift to many staff over a date range',
    selectStaff: isZH ? '選擇員工（可多選）' : 'Select Staff (multi-select)',
    selectShift: isZH ? '更別類型' : 'Shift Type',
    dateRange: isZH ? '日期範圍' : 'Date Range',
    selectDays: isZH ? '適用星期' : 'Apply to Weekdays',
    preview: isZH ? '預覽' : 'Preview',
    assignments: isZH ? '個排班格' : ' cells',
    cancel: isZH ? '取消' : 'Cancel',
    close: isZH ? '關閉' : 'Close',
    create: isZH ? '批量建立' : 'Create All',
    allRanks: isZH ? '所有職級' : 'All Ranks',
    overwrite: isZH ? '覆寫已有更次的格子' : 'Overwrite cells that already have a shift',
    overwriteHint: isZH ? '不勾選時，已有更次的格子會跳過並列出。' : 'Unticked, occupied cells are skipped and reported.',
  }
  const errorText: Record<string, string> = {
    select_shift: isZH ? '請選擇更別' : 'Select a shift type',
    select_staff: isZH ? '請先選擇員工' : 'Select staff first',
    bad_range: isZH ? '日期範圍不正確' : 'Check the date range',
    select_days: isZH ? '請選擇至少一個星期' : 'Select at least one weekday',
    no_matching_dates: isZH ? '日期範圍內沒有符合的星期' : 'No matching dates in range',
    too_many_cells: isZH ? '一次最多 1000 格，請縮小範圍' : 'Limited to 1000 cells per request',
  }

  const [selectedStaffIds, setSelectedStaffIds] = useState<string[]>([])
  const [shiftType, setShiftType] = useState('')
  const [dateStart, setDateStart] = useState(periodStart)
  const [dateEnd, setDateEnd] = useState(periodEnd)
  const [selectedDays, setSelectedDays] = useState<number[]>([0, 1, 2, 3, 4])
  const [rankFilter, setRankFilter] = useState('ALL')
  const [overwrite, setOverwrite] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<BulkAssignResult | null>(null)

  const ranks = useMemo(() => ['ALL', ...Array.from(new Set(staff.map(s => s.rank))).sort()], [staff])
  const filteredStaff = useMemo(
    () => rankFilter === 'ALL' ? staff : staff.filter(s => s.rank === rankFilter),
    [staff, rankFilter],
  )
  const matchingDates = useMemo(
    () => expandBulkDates(dateStart, dateEnd, selectedDays),
    [dateStart, dateEnd, selectedDays],
  )
  const totalAssignments = selectedStaffIds.length * matchingDates.length
  const formError = bulkAssignError({
    staffCount: selectedStaffIds.length, shiftType, dateStart, dateEnd,
    weekdays: selectedDays,
  })

  const toggleDay = (day: number) =>
    setSelectedDays(prev => prev.includes(day) ? prev.filter(d => d !== day) : [...prev, day].sort())
  const toggleStaff = (id: string) =>
    setSelectedStaffIds(prev => prev.includes(id) ? prev.filter(s => s !== id) : [...prev, id])
  const selectAllFiltered = () => {
    const ids = filteredStaff.map(s => s.id)
    setSelectedStaffIds(prev => {
      const allSelected = ids.every(id => prev.includes(id))
      if (allSelected) return prev.filter(id => !ids.includes(id))
      return [...new Set([...prev, ...ids])]
    })
  }

  async function handleCreate() {
    if (formError || busy) return
    setBusy(true)
    setError('')
    try {
      const created = await api.bulkAssign({
        roster_version_id: rosterVersionId,
        staff_ids: selectedStaffIds,
        date_start: dateStart,
        date_end: dateEnd,
        shift_type: shiftType,
        weekdays: selectedDays,
        overwrite,
      })
      setResult(created)
      onBatchCreated(created)
    } catch (e) {
      // Keep the selection so the manager can fix and retry; nothing is
      // reported as created unless the backend confirmed it.
      setError(e instanceof Error ? e.message : (isZH ? '批量排更失敗' : 'Bulk assign failed'))
    } finally {
      setBusy(false)
    }
  }

  const staffName = (id: string) => {
    const member = staff.find(s => s.id === id)
    return member ? (member.name_en || member.name) : id
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent className="w-[min(96vw,700px)] max-w-none rounded-2xl max-h-[90vh] overflow-hidden p-0">
        <div className="flex flex-col max-h-[90vh]">
          <DialogHeader className="px-6 pt-6 pb-3 border-b border-gray-100">
            <div className="flex items-center gap-3">
              <div className="w-11 h-11 rounded-xl flex items-center justify-center text-xl shrink-0" style={{ background: '#fce8f3' }}>📋</div>
              <div>
                <DialogTitle className="text-lg font-bold">{L.title}</DialogTitle>
                <p className="text-xs font-semibold mt-0.5" style={{ color: PINK }}>{L.subtitle}</p>
              </div>
            </div>
          </DialogHeader>

          <div className="px-6 py-4 overflow-y-auto space-y-4">
            <div>
              <label className="text-[9px] font-bold text-gray-500 uppercase tracking-wider">{L.selectShift}</label>
              <Select value={shiftType} onValueChange={setShiftType}>
                <SelectTrigger className="mt-1.5 rounded-xl bg-gray-50 border-gray-200">
                  <SelectValue placeholder={L.selectShift} />
                </SelectTrigger>
                <SelectContent>
                  {shiftDefs.filter(sd => sd.available_for_assignment !== false).map(sd => (
                    <SelectItem key={sd.id} value={sd.shift_type}>
                      {sd.shift_type}{sd.label ? ` · ${sd.label}` : ''} ({sd.start_time?.slice(0, 5) || '?'}-{sd.end_time?.slice(0, 5) || '?'})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div>
              <label className="text-[9px] font-bold text-gray-500 uppercase tracking-wider">{L.dateRange}</label>
              <div className="mt-1.5 flex items-center gap-2">
                <input type="date" value={dateStart} min={periodStart} max={periodEnd}
                  onChange={(e) => setDateStart(e.target.value)}
                  className="rounded-xl border border-gray-200 bg-gray-50 px-3 py-2 text-xs" />
                <span className="text-xs text-gray-400">→</span>
                <input type="date" value={dateEnd} min={periodStart} max={periodEnd}
                  onChange={(e) => setDateEnd(e.target.value)}
                  className="rounded-xl border border-gray-200 bg-gray-50 px-3 py-2 text-xs" />
              </div>
            </div>

            <div>
              <label className="text-[9px] font-bold text-gray-500 uppercase tracking-wider">{L.selectDays}</label>
              <div className="flex gap-2 mt-1.5">
                {(isZH ? WEEKDAYS_ZH : WEEKDAYS_EN).map((day, i) => (
                  <button key={i} type="button" onClick={() => toggleDay(i)}
                    aria-pressed={selectedDays.includes(i)}
                    className="w-9 h-9 rounded-lg text-xs font-bold border transition-all"
                    style={{
                      background: selectedDays.includes(i) ? PINK : '#fff',
                      color: selectedDays.includes(i) ? '#fff' : '#6b7280',
                      borderColor: selectedDays.includes(i) ? PINK : '#e5e7eb',
                    }}>
                    {day}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label className="text-[9px] font-bold text-gray-500 uppercase tracking-wider">{L.selectStaff}</label>
                <div className="flex items-center gap-2">
                  <select value={rankFilter} onChange={e => setRankFilter(e.target.value)}
                    className="text-[10px] px-2 py-1 border border-gray-200 rounded-lg bg-white">
                    {ranks.map(r => <option key={r} value={r}>{r === 'ALL' ? L.allRanks : r}</option>)}
                  </select>
                  <button type="button" onClick={selectAllFiltered}
                    className="text-[10px] font-semibold" style={{ color: PINK }}>
                    {isZH ? '全選/取消' : 'Toggle All'}
                  </button>
                </div>
              </div>
              <div className="max-h-48 overflow-y-auto border border-gray-200 rounded-xl p-2 space-y-1">
                {filteredStaff.map(s => (
                  <label key={s.id} className="flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-gray-50 cursor-pointer">
                    <input type="checkbox" checked={selectedStaffIds.includes(s.id)}
                      onChange={() => toggleStaff(s.id)} className="rounded border-gray-300" />
                    <span className="text-xs font-medium">{s.name_en || s.name}</span>
                    <span className="text-[10px] text-gray-400">({s.rank})</span>
                  </label>
                ))}
              </div>
            </div>

            <label className="flex items-start gap-2 cursor-pointer">
              <input type="checkbox" checked={overwrite}
                onChange={(e) => setOverwrite(e.target.checked)}
                className="mt-0.5 rounded border-gray-300" />
              <span>
                <span className="block text-xs font-semibold text-gray-700">{L.overwrite}</span>
                <span className="block text-[10px] text-gray-400">{L.overwriteHint}</span>
              </span>
            </label>

            {totalAssignments > 0 && !result && (
              <div className="rounded-xl p-3 text-center" style={{ background: '#fce8f3' }}>
                <div className="text-sm font-bold" style={{ color: PINK }}>
                  {L.preview}: {totalAssignments}{L.assignments}
                </div>
                <div className="text-[10px] text-gray-500 mt-1">
                  {selectedStaffIds.length} {isZH ? '名員工' : 'staff'} × {matchingDates.length} {isZH ? '日' : 'days'}
                </div>
              </div>
            )}

            {error && <div role="alert" className="text-xs text-rose-600">{error}</div>}

            {result && (
              <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
                <div className="font-bold">
                  {isZH
                    ? `已建立 ${result.created} 格、更新 ${result.updated} 格、跳過 ${result.skipped.length} 格`
                    : `Created ${result.created}, updated ${result.updated}, skipped ${result.skipped.length}`}
                </div>
                {result.skipped.length > 0 && (
                  <ul className="mt-1 max-h-24 overflow-y-auto text-[10px] text-emerald-700">
                    {result.skipped.slice(0, 20).map((item, i) => (
                      <li key={i}>{staffName(item.staff_id)} · {item.date} · {item.reason}</li>
                    ))}
                    {result.skipped.length > 20 && (
                      <li>{isZH ? `…另有 ${result.skipped.length - 20} 格` : `…and ${result.skipped.length - 20} more`}</li>
                    )}
                  </ul>
                )}
              </div>
            )}
          </div>

          <div className="px-6 py-4 border-t border-gray-100 flex items-center justify-between">
            <Button variant="outline" onClick={onClose} className="rounded-xl text-xs">
              {result ? L.close : L.cancel}
            </Button>
            <Button onClick={handleCreate} disabled={busy || !!formError}
              title={formError ? errorText[formError] : undefined}
              className="rounded-xl text-xs text-white" style={{ background: PINK }}>
              {busy ? '…' : `${L.create} (${totalAssignments})`}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
