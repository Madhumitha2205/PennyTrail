export type StatusTone = 'success' | 'warning' | 'danger' | 'info' | 'neutral'

export interface StatusMeta {
  label: string
  tone: StatusTone
}

const STATUS_META_MAP: Record<string, StatusMeta> = {
  matched_exact: { label: 'Matched Exact', tone: 'success' },
  split_matched: { label: 'Split Matched', tone: 'success' },
  partially_paid: { label: 'Partially Paid', tone: 'info' },
  matched_with_discrepancy: { label: 'Matched with Discrepancy', tone: 'warning' },
  missing_bank_transaction: { label: 'Missing Bank Txn', tone: 'warning' },
  missing_payment: { label: 'Missing Payment', tone: 'warning' },
  ambiguous: { label: 'Ambiguous', tone: 'warning' },
  currency_mismatch: { label: 'Currency Mismatch', tone: 'danger' },
  duplicate: { label: 'Duplicate', tone: 'danger' },
  unmatched_invoice: { label: 'Unmatched Invoice', tone: 'danger' },
  unmatched_payment: { label: 'Unmatched Payment', tone: 'danger' },
  orphan_bank_transaction: { label: 'Orphan Bank Txn', tone: 'danger' },
  completed: { label: 'Completed', tone: 'success' },
  ingested: { label: 'Ingested', tone: 'info' },
  running: { label: 'Running', tone: 'info' },
  pending: { label: 'Pending', tone: 'neutral' },
  failed: { label: 'Failed', tone: 'danger' },
}

export function getStatusMeta(status: string): StatusMeta {
  const found = STATUS_META_MAP[status]
  if (found) return found
  return {
    label: status
      .split('_')
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(' '),
    tone: 'neutral',
  }
}

export function formatMinorUnits(
  amountMinorUnits: number | null | undefined,
  currency: string | null | undefined = 'INR',
): string {
  if (amountMinorUnits === null || amountMinorUnits === undefined) {
    return '—'
  }
  const code = (currency || 'INR').toUpperCase()
  const major = amountMinorUnits / 100
  try {
    return new Intl.NumberFormat(code === 'INR' ? 'en-IN' : 'en-US', {
      style: 'currency',
      currency: code,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(major)
  } catch {
    return `${code} ${major.toFixed(2)}`
  }
}

export function formatSignedMinorUnits(
  amountMinorUnits: number | null | undefined,
  currency: string | null | undefined = 'INR',
): string {
  if (amountMinorUnits === null || amountMinorUnits === undefined) {
    return '—'
  }
  if (amountMinorUnits === 0) {
    return formatMinorUnits(0, currency)
  }
  const prefix = amountMinorUnits > 0 ? '+' : '-'
  return `${prefix}${formatMinorUnits(Math.abs(amountMinorUnits), currency)}`
}

export function formatConfidenceScore(score: string | null | undefined): string {
  if (score === null || score === undefined || score === '') {
    return '—'
  }
  const numeric = Number(score)
  if (Number.isNaN(numeric)) {
    return score
  }
  return `${numeric.toFixed(1)} / 100`
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

export function formatIdList(ids: string[]): string {
  if (!ids || ids.length === 0) return '—'
  return ids.join(', ')
}
