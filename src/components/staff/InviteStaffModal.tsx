'use client'
import { useState } from 'react'
import { api } from '@/lib/api'

const RANKS = ['RN','EN','HW','HCA','CW','PCW','AW','PTA','OTA','SW','PT','OT']

export function InviteStaffModal({ isZH, onClose, onInvited }: {
  isZH: boolean; onClose: () => void; onInvited: () => void
}) {
  const [email, setEmail] = useState(''); const [name, setName] = useState('')
  const [rank, setRank] = useState('CW'); const [role, setRole] = useState('staff')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState('')
  const [tempPassword, setTempPassword] = useState('')
  const field = 'mt-1.5 w-full px-3.5 py-2.5 border border-gray-200 rounded-xl text-sm bg-gray-50'
  const label = 'text-[9px] font-bold text-gray-500 uppercase tracking-wider'
  async function submit() {
    setBusy(true); setErr('')
    try {
      const r = await api.inviteStaff({ email: email.trim(), name: name.trim(), rank, role })
      setTempPassword(r.temporary_password); onInvited()
    } catch (e) { setErr(e instanceof Error ? e.message : 'Invite failed') }
    finally { setBusy(false) }
  }
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-6" style={{ background: 'rgba(0,0,0,0.4)' }} onClick={onClose}>
      <div className="bg-white w-full max-w-lg rounded-2xl shadow-2xl p-6 space-y-4" onClick={(e) => e.stopPropagation()}>
        <h2 className="text-lg font-bold">{isZH ? '邀請員工開戶' : 'Invite staff account'}</h2>
        {tempPassword ? (
          <div className="space-y-3">
            <p className="text-sm text-emerald-700">{isZH ? '帳戶已建立。臨時密碼只顯示一次，請交俾員工，首次登入後更改。' : 'Account created. Temporary password shown once; hand it to the staff member to change on first login.'}</p>
            <code className="block break-all rounded-xl bg-slate-50 p-3 text-sm">{email} / {tempPassword}</code>
            <button type="button" onClick={onClose} className="rounded-xl bg-pink-500 px-4 py-2.5 text-sm font-semibold text-white">{isZH ? '完成' : 'Done'}</button>
          </div>
        ) : (
          <>
            <div><label className={label}>{isZH ? '電郵' : 'Email'} *</label>
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} className={field} /></div>
            <div><label className={label}>{isZH ? '姓名' : 'Name'} *</label>
              <input value={name} onChange={(e) => setName(e.target.value)} className={field} /></div>
            <div className="grid grid-cols-2 gap-3">
              <div><label className={label}>{isZH ? '職級' : 'Rank'}</label>
                <select value={rank} onChange={(e) => setRank(e.target.value)} className={field}>
                  {RANKS.map((r) => <option key={r} value={r}>{r}</option>)}
                </select></div>
              <div><label className={label}>{isZH ? '帳戶角色' : 'Account role'}</label>
                <select value={role} onChange={(e) => setRole(e.target.value)} className={field}>
                  <option value="staff">{isZH ? '員工' : 'Staff'}</option>
                  <option value="scheduler">{isZH ? '排更員' : 'Scheduler'}</option>
                  <option value="admin">{isZH ? '行政' : 'Admin'}</option>
                </select></div>
            </div>
            {err && <p role="alert" className="text-sm text-rose-700">{err}</p>}
            <div className="flex gap-2">
              <button type="button" onClick={onClose} className="rounded-xl border px-4 py-2.5 text-sm">{isZH ? '取消' : 'Cancel'}</button>
              <button type="button" disabled={busy || !email.trim() || !name.trim()} onClick={() => void submit()}
                className="rounded-xl bg-pink-500 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">
                {busy ? '…' : (isZH ? '建立帳戶' : 'Create account')}</button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
