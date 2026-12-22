import type { NaacReview } from './apiTypes'

export function reviewNotes(review: NaacReview | null | undefined, zh: boolean) {
  if (!review) return []
  const notes: string[] = []
  if (review.ratio_days < review.period_days) {
    const days = `${review.ratio_days}/${review.period_days}`
    notes.push(zh ? `已核對人手比例的日數 ${days}。其餘日子資料不足。` :
      `Staffing ratios checked on ${days} days. The remaining days lack data.`)
  }
  if (!review.floor_rules_configured) {
    notes.push(zh ? '尚未設定各樓層最低人手。' : 'Floor staffing minimums are not configured.')
  }
  if (review.recovery_count) {
    notes.push(zh ? `下期須安排 ${review.recovery_count} 個休息更次。` :
      `Schedule ${review.recovery_count} rest ${review.recovery_count === 1 ? 'day' : 'days'} next period.`)
  }
  return notes
}
