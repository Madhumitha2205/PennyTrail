import type { DuplicateSummary, ReconciliationSummary } from '../types/reconciliation'
import { formatDateTime, getStatusMeta } from '../utils/format'
import { StatusBadge } from './StatusBadge'

interface SummaryOverviewProps {
  runId: string
  runStatus: string
  completedAt: string | null
  summary: ReconciliationSummary
  duplicateDetection: DuplicateSummary
  activeStatusFilter: string
  onSelectStatusFilter: (status: string) => void
}

export function SummaryOverview({
  runId,
  runStatus,
  completedAt,
  summary,
  duplicateDetection,
  activeStatusFilter,
  onSelectStatusFilter,
}: SummaryOverviewProps) {
  const statusEntries = Object.entries(summary.status_counts).sort(
    ([, a], [, b]) => b - a,
  )

  return (
    <section className="overview-section" aria-label="Run overview and summary metrics">
      <div className="run-meta-bar">
        <div className="run-meta-primary">
          <span className="meta-label">Run ID</span>
          <code className="run-id-code" title={runId}>
            {runId}
          </code>
          <StatusBadge status={runStatus} />
        </div>
        <div className="run-meta-secondary">
          <span className="meta-item">
            <span className="meta-label">Completed</span>
            <span className="meta-value">{formatDateTime(completedAt)}</span>
          </span>
          <span className="meta-item">
            <span className="meta-label">Duplicate Groups</span>
            <span className="meta-value tabular-nums">
              {duplicateDetection.duplicate_group_count} ({duplicateDetection.flagged_record_count} flagged)
            </span>
          </span>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">Total Invoices</span>
          <span className="kpi-value tabular-nums">{summary.total_invoices}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Total Payments</span>
          <span className="kpi-value tabular-nums">{summary.total_payments}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Bank Transactions</span>
          <span className="kpi-value tabular-nums">{summary.total_bank_transactions}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Total Source Records</span>
          <span className="kpi-value tabular-nums">{summary.total_records}</span>
        </div>
        <div className="kpi-card kpi-card--success">
          <span className="kpi-label">Matched Count</span>
          <span className="kpi-value tabular-nums">{summary.matched_count}</span>
        </div>
        <div className="kpi-card kpi-card--danger">
          <span className="kpi-label">Unmatched Count</span>
          <span className="kpi-value tabular-nums">{summary.unmatched_count}</span>
        </div>
        <div className="kpi-card kpi-card--warning">
          <span className="kpi-label">Discrepancy Count</span>
          <span className="kpi-value tabular-nums">{summary.discrepancy_count}</span>
        </div>
      </div>

      {statusEntries.length > 0 && (
        <div className="status-breakdown" role="group" aria-label="Filter by outcome status">
          <span className="breakdown-label">Outcome Breakdown:</span>
          <button
            type="button"
            className={`status-pill ${activeStatusFilter === '' ? 'is-active' : ''}`}
            onClick={() => onSelectStatusFilter('')}
          >
            All
          </button>
          {statusEntries.map(([statusKey, count]) => {
            const { label } = getStatusMeta(statusKey)
            const isActive = activeStatusFilter === statusKey
            return (
              <button
                key={statusKey}
                type="button"
                className={`status-pill ${isActive ? 'is-active' : ''}`}
                onClick={() => onSelectStatusFilter(isActive ? '' : statusKey)}
                aria-pressed={isActive}
              >
                <span>{label}</span>
                <span className="pill-count tabular-nums">{count}</span>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
