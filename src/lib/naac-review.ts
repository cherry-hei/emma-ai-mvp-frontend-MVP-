import type { NaacReview } from './apiTypes'

export function reviewNotes(review: NaacReview | null | undefined, zh: boolean) {
  if (!review) return []
  const notes: string[] = []
  if (review.ratio_configured !== false && review.ratio_days < review.period_days) {
    const days = `${review.ratio_days}/${review.period_days}`
    notes.push(zh ? `已核對人手比例的日數 ${days}。其餘日子資料不足。` :
      `Staffing ratios checked on ${days} days. The remaining days lack data.`)
  }
  if (review.floor_configured !== false && review.floor_days < review.period_days) {
    const days = `${review.floor_days}/${review.period_days}`
    notes.push(zh ? `有核對樓層最低人手的日數為 ${days}。請核實適用日期。` :
      `Floor minimums checked on ${days} days. Verify which days need coverage.`)
  }
  if (review.recovery_count) {
    notes.push(zh ? `下期須安排 ${review.recovery_count} 個休息更次。` :
      `Schedule ${review.recovery_count} rest ${review.recovery_count === 1 ? 'day' : 'days'} next period.`)
  }
  return notes
}
