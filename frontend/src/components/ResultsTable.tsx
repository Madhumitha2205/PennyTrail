import type { ReconciliationMatch } from '../types/reconciliation'
import {
  formatConfidenceScore,
  formatIdList,
  formatMinorUnits,
  formatSignedMinorUnits,
} from '../utils/format'
import { StatusBadge } from './StatusBadge'

interface ResultsTableProps {
  matches: ReconciliationMatch[]
  totalMatches: number
  limit: number
  offset: number
  loading: boolean
  selectedMatchId: string | null
  onSelectMatch: (match: ReconciliationMatch) => void
  onPageChange: (nextOffset: number) => void
  onClearFilters: () => void
  hasActiveFilters: boolean
}

function getPrimaryAmount(match: ReconciliationMatch): number | null {
  return (
    match.invoice_amount_paise ??
    match.payment_amount_paise ??
    match.bank_amount_paise
  )
}

function getAmountDifferencePaise(match: ReconciliationMatch): number | null {
  if (match.discrepancies.length > 0) {
    const withDiff = match.discrepancies.find((d) => d.difference_paise !== null)
    if (withDiff && withDiff.difference_paise !== null) {
      return withDiff.difference_paise
    }
  }
  if (match.remaining_amount_paise !== null && match.remaining_amount_paise !== 0) {
    return match.remaining_amount_paise
  }
  return null
}

function getSummaryReason(match: ReconciliationMatch): string {
  if (match.discrepancies.length > 0 && match.discrepancies[0].description) {
    return match.discrepancies[0].description
  }
  if (match.explanations.length > 0) {
    return match.explanations[0]
  }
  return '—'
}

export function ResultsTable({
  matches,
  totalMatches,
  limit,
  offset,
  loading,
  selectedMatchId,
  onSelectMatch,
  onPageChange,
  onClearFilters,
  hasActiveFilters,
}: ResultsTableProps) {
  const startItem = totalMatches === 0 ? 0 : offset + 1
  const endItem = Math.min(offset + matches.length, totalMatches)
  const canPrev = offset > 0
  const canNext = offset + limit < totalMatches

  if (!loading && matches.length === 0) {
    return (
      <div className="empty-state" role="status">
        <h3>No reconciliation results match your criteria</h3>
        <p>
          {hasActiveFilters
            ? 'Try clearing or adjusting your status filter or identifier search.'
            : 'This reconciliation run has no persisted match records.'}
        </p>
        {hasActiveFilters && (
          <button type="button" className="btn btn--secondary" onClick={onClearFilters}>
            Clear Filters
          </button>
        )}
      </div>
    )
  }

  return (
    <div className="table-card">
      <div className={`table-scroll ${loading ? 'is-loading' : ''}`}>
        <table className="results-table">
          <thead>
            <tr>
              <th scope="col">Match ID</th>
              <th scope="col">Invoice ID(s)</th>
              <th scope="col">Payment ID(s)</th>
              <th scope="col">Bank Txn ID(s)</th>
              <th scope="col">Status</th>
              <th scope="col" className="num-col">Confidence</th>
              <th scope="col" className="num-col">Amount</th>
              <th scope="col" className="num-col">Diff / Remaining</th>
              <th scope="col">Explanation / Reason</th>
            </tr>
          </thead>
          <tbody>
            {matches.map((match) => {
              const isSelected = selectedMatchId === match.match_id
              const primaryAmount = getPrimaryAmount(match)
              const diffAmount = getAmountDifferencePaise(match)
              const reason = getSummaryReason(match)

              return (
                <tr
                  key={match.match_id}
                  className={isSelected ? 'is-selected' : ''}
                  tabIndex={0}
                  aria-selected={isSelected}
                  onClick={() => onSelectMatch(match)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      onSelectMatch(match)
                    }
                  }}
                >
                  <td className="mono-cell">
                    <div className="match-id-wrap">
                      <span>{match.match_id}</span>
                      {match.duplicate_group_id && (
                        <span className="mini-tag" title={`Duplicate group ${match.duplicate_group_id}`}>
                          DUP
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="mono-cell">{formatIdList(match.invoice_ids)}</td>
                  <td className="mono-cell">{formatIdList(match.payment_ids)}</td>
                  <td className="mono-cell">{formatIdList(match.bank_transaction_ids)}</td>
                  <td>
                    <StatusBadge status={match.status} />
                  </td>
                  <td className="num-col tabular-nums">
                    {formatConfidenceScore(match.confidence_score)}
                  </td>
                  <td className="num-col tabular-nums">
                    {formatMinorUnits(primaryAmount, match.currency)}
                  </td>
                  <td className="num-col tabular-nums">
                    {diffAmount !== null ? (
                      <span className="diff-highlight">
                        {formatSignedMinorUnits(diffAmount, match.currency)}
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td className="reason-cell" title={reason}>
                    {reason}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="pagination-bar">
        <span className="pagination-info tabular-nums">
          Showing {startItem}–{endItem} of {totalMatches} results
        </span>
        <div className="pagination-actions">
          <button
            type="button"
            className="btn btn--secondary"
            disabled={!canPrev || loading}
            onClick={() => onPageChange(Math.max(0, offset - limit))}
          >
            Previous
          </button>
          <button
            type="button"
            className="btn btn--secondary"
            disabled={!canNext || loading}
            onClick={() => onPageChange(offset + limit)}
          >
            Next
          </button>
        </div>
      </div>
    </div>
  )
}
