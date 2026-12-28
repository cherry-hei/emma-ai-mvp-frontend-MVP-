// Pure validation for the change-password form, mirroring the backend
// ChangePasswordRequest rules (min 8 chars, must differ from current).

export type ChangePasswordError =
  | 'current_required'
  | 'too_short'
  | 'same_as_current'
  | 'confirm_mismatch'

export function validateChangePassword(input: {
  currentPassword: string
  newPassword: string
  confirmPassword: string
}): ChangePasswordError | null {
  if (!input.currentPassword) return 'current_required'
  if (input.newPassword.length < 8) return 'too_short'
  if (input.newPassword === input.currentPassword) return 'same_as_current'
  if (input.newPassword !== input.confirmPassword) return 'confirm_mismatch'
  return null
}
