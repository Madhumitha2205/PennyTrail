import { getStatusMeta } from '../utils/format'

interface StatusBadgeProps {
  status: string
}

export function StatusBadge({ status }: StatusBadgeProps) {
  const { label, tone } = getStatusMeta(status)
  return <span className={`status-badge status-badge--${tone}`}>{label}</span>
}
