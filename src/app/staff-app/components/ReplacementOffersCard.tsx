'use client'

// Staff-facing replacement-offer inbox (issue #19). The backend loop
// (manager offers -> staff answers -> manager commits) and the
// GET/PATCH /me/replacement-offers endpoints already existed; what was
// missing was any staff screen that showed the offer or let the person
// asked answer it. Accepting here is not being rostered - the manager
// still approves in the Alert Centre, and the copy says so.
import { useCallback, useEffect, useState } from 'react'
import { api } from '@/lib/api'
import type { ReplacementOffer } from '@/lib/apiTypes'
import { useLang } from '@/components/layout/LanguageContext'

export default function ReplacementOffersCard({ onChange }: { onChange?: () => void }) {
  const { t } = useLang()
  const [offers, setOffers] = useState<ReplacementOffer[]>([])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notes, setNotes] = useState<Record<string, string>>({})

  const load = useCallback(async () => {
    try {
      const rows = await api.myReplacementOffers()
      // Pending needs an answer; accepted is shown so the staff member can
      // see it is waiting on the manager rather than wondering if it landed.
      setOffers(rows.filter((o) => o.status === 'pending' || o.status === 'accepted'))
    } catch {
      setOffers([]) // soft-fail: home screen must not break on the inbox
    }
  }, [])

  useEffect(() => { void load() }, [load])

  async function respond(offer: ReplacementOffer, accept: boolean) {
    if (busy) return
    setBusy(offer.id)
    setError('')
    try {
      const updated = await api.respondReplacementOffer(
        offer.id, accept, notes[offer.id]?.trim() || undefined)
      setOffers((current) => accept
        ? current.map((o) => (o.id === offer.id ? { ...o, ...updated } : o))
        : current.filter((o) => o.id !== offer.id))
      onChange?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : t('sa_offer_failed'))
      void load() // the offer may have been withdrawn/superseded meanwhile
    } finally {
      setBusy('')
    }
  }

  if (!offers.length && !error) return null

  return (
    <section className="rounded-2xl border border-[#f6d3da] bg-[#fdf4f6] p-4 shadow-sm">
      <h3 className="text-sm font-semibold text-gray-900">{t('sa_offer_title')}</h3>
      <p className="mt-1 text-xs leading-relaxed text-gray-600">{t('sa_offer_body')}</p>
      {error && (
        <p role="alert" className="mt-2 rounded-lg bg-rose-50 p-2 text-xs text-rose-700">{error}</p>
      )}
      <div className="mt-3 space-y-3">
        {offers.map((offer) => (
          <div key={offer.id} className="rounded-xl bg-white p-3">
            <p className="text-sm font-semibold text-gray-900">
              {[offer.shift_date || offer.incident_date, offer.shift_type, offer.shift_window]
                .filter(Boolean).join(' · ') || offer.incident_type || '-'}
            </p>
            {offer.note && <p className="mt-1 text-xs text-gray-500">{offer.note}</p>}
            {offer.status === 'accepted' ? (
              <p className="mt-2 text-xs font-medium text-emerald-600">{t('sa_offer_accepted')}</p>
            ) : (
              <>
                <input
                  type="text"
                  value={notes[offer.id] ?? ''}
                  onChange={(e) => setNotes((n) => ({ ...n, [offer.id]: e.target.value }))}
                  placeholder={t('sa_offer_note')}
                  maxLength={500}
                  className="mt-2 w-full rounded-lg border border-gray-200 bg-white p-2 text-sm text-gray-800"
                />
                <div className="mt-2 flex gap-2">
                  <button
                    type="button"
                    disabled={busy === offer.id}
                    onClick={() => respond(offer, true)}
                    className="flex-1 rounded-xl bg-[#e87a8e] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-40"
                  >
                    {t('sa_offer_accept')}
                  </button>
                  <button
                    type="button"
                    disabled={busy === offer.id}
                    onClick={() => respond(offer, false)}
                    className="flex-1 rounded-xl border border-gray-200 bg-white px-4 py-2.5 text-sm font-medium text-gray-600 disabled:opacity-40"
                  >
                    {t('sa_offer_decline')}
                  </button>
                </div>
              </>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}
