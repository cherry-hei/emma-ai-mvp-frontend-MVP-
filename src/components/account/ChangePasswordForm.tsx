'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { validateChangePassword } from '@/lib/account-password'
import { useLang } from '@/components/layout/LanguageContext'

/**
 * Change own password (manager settings + staff profile share this form).
 * The backend verifies the current password before updating via Supabase
 * Auth; success is only shown after the backend confirms.
 */
export function ChangePasswordForm() {
  const { lang } = useLang()
  const isZH = lang === 'zh'
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)

  const errorText: Record<string, string> = {
    current_required: isZH ? '請輸入目前密碼' : 'Enter your current password',
    too_short: isZH ? '新密碼最少 8 個字元' : 'New password must be at least 8 characters',
    same_as_current: isZH ? '新密碼不可與目前密碼相同' : 'New password must differ from the current one',
    confirm_mismatch: isZH ? '兩次輸入的新密碼不一致' : 'New passwords do not match',
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setError('')
    setDone(false)
    const invalid = validateChangePassword({ currentPassword, newPassword, confirmPassword })
    if (invalid) {
      setError(errorText[invalid])
      return
    }
    setBusy(true)
    try {
      await api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      })
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setDone(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : (isZH ? '更改密碼失敗' : 'Password change failed'))
    } finally {
      setBusy(false)
    }
  }

  const inputCls = 'mt-1 w-full rounded-lg border border-gray-200 bg-white p-2 text-sm text-gray-800'
  return (
    <form onSubmit={submit} className="space-y-3">
      <label className="block text-xs text-gray-500">
        {isZH ? '目前密碼' : 'Current password'}
        <input type="password" autoComplete="current-password" value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)} className={inputCls} />
      </label>
      <label className="block text-xs text-gray-500">
        {isZH ? '新密碼（最少 8 個字元）' : 'New password (at least 8 characters)'}
        <input type="password" autoComplete="new-password" value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)} className={inputCls} />
      </label>
      <label className="block text-xs text-gray-500">
        {isZH ? '確認新密碼' : 'Confirm new password'}
        <input type="password" autoComplete="new-password" value={confirmPassword}
          onChange={(e) => setConfirmPassword(e.target.value)} className={inputCls} />
      </label>
      {error && <p role="alert" className="text-xs text-rose-600">{error}</p>}
      {done && (
        <p role="status" className="text-xs text-emerald-600">
          {isZH ? '密碼已更改。其他裝置可能需要重新登入。' : 'Password changed. Other devices may need to sign in again.'}
        </p>
      )}
      <button type="submit" disabled={busy}
        className="w-full rounded-xl bg-[#E8187A] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-60">
        {busy ? '…' : (isZH ? '更改密碼' : 'Change password')}
      </button>
    </form>
  )
}
