import { useEffect } from 'react'
import type {
  DuplicateGroupSummary,
  ReconciliationMatch,
} from '../types/reconciliation'
import {
  formatConfidenceScore,
  formatIdList,
  formatMinorUnits,
  formatSignedMinorUnits,
} from '../utils/format'
import { StatusBadge } from './StatusBadge'

interface MatchDetailDrawerProps {
  match: ReconciliationMatch | null
  duplicateGroups: DuplicateGroupSummary[]
  onClose: () => void
}

export function MatchDetailDrawer({
  match,
  duplicateGroups,
  onClose,
}: MatchDetailDrawerProps) {
  useEffect(() => {
    if (!match) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [match, onClose])

  if (!match) return null

  const duplicateGroup = match.duplicate_group_id
    ? duplicateGroups.find((g) => g.group_id === match.duplicate_group_id) ?? null
    : null

  return (
    <div
      className="drawer-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose()
        }
      }}
    >
      <aside
        className="detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
      >
        <div className="drawer-header">
          <div>
            <span className="drawer-eyebrow">Match Inspection</span>
            <h2 id="drawer-title" className="drawer-title">
              <code>{match.match_id}</code>
            </h2>
          </div>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={onClose}
            aria-label="Close match details"
          >
            Close
          </button>
        </div>

        <div className="drawer-body">
          <div className="drawer-status-row">
            <StatusBadge status={match.status} />
            <span className="confidence-pill tabular-nums">
              Confidence: {formatConfidenceScore(match.confidence_score)}
            </span>
            {match.currency && <span className="currency-pill">{match.currency}</span>}
          </div>

          <section className="drawer-section">
            <h3>Linked Record Identifiers</h3>
            <dl className="detail-kv-grid">
              <div>
                <dt>Invoice ID(s)</dt>
                <dd className="mono-text">{formatIdList(match.invoice_ids)}</dd>
              </div>
              <div>
                <dt>Payment ID(s)</dt>
                <dd className="mono-text">{formatIdList(match.payment_ids)}</dd>
              </div>
              <div>
                <dt>Bank Transaction ID(s)</dt>
                <dd className="mono-text">{formatIdList(match.bank_transaction_ids)}</dd>
              </div>
            </dl>
          </section>

          <section className="drawer-section">
            <h3>Monetary Breakdown</h3>
            <div className="amount-grid">
              <div className="amount-box">
                <span className="amount-label">Invoice Amount</span>
                <span className="amount-val tabular-nums">
                  {formatMinorUnits(match.invoice_amount_paise, match.currency)}
                </span>
              </div>
              <div className="amount-box">
                <span className="amount-label">Payment Amount</span>
                <span className="amount-val tabular-nums">
                  {formatMinorUnits(match.payment_amount_paise, match.currency)}
                </span>
              </div>
              <div className="amount-box">
                <span className="amount-label">Bank Amount</span>
                <span className="amount-val tabular-nums">
                  {formatMinorUnits(match.bank_amount_paise, match.currency)}
                </span>
              </div>
              <div className="amount-box">
                <span className="amount-label">Remaining / Unsettled</span>
                <span className="amount-val tabular-nums">
                  {formatMinorUnits(match.remaining_amount_paise, match.currency)}
                </span>
              </div>
            </div>
          </section>

          <section className="drawer-section">
            <h3>Reconciliation Explanations</h3>
            {match.explanations.length > 0 ? (
              <ul className="explanation-list">
                {match.explanations.map((item, idx) => (
                  <li key={`${idx}-${item}`}>{item}</li>
                ))}
              </ul>
            ) : (
              <p className="muted-text">No explanation notes recorded.</p>
            )}
          </section>

          {match.discrepancies.length > 0 && (
            <section className="drawer-section">
              <h3>Discrepancy Details</h3>
              <div className="stack-list">
                {match.discrepancies.map((disc, idx) => (
                  <div key={`${disc.kind}-${idx}`} className="subcard subcard--warning">
                    <div className="subcard-header">
                      <strong>{disc.kind.replace(/_/g, ' ')}</strong>
                      {disc.difference_paise !== null && (
                        <span className="tabular-nums diff-highlight">
                          {formatSignedMinorUnits(disc.difference_paise, match.currency)}
                        </span>
                      )}
                    </div>
                    <p>{disc.description}</p>
                    <div className="subcard-meta">
                      {disc.expected_amount_paise !== null && (
                        <span>
                          Expected: {formatMinorUnits(disc.expected_amount_paise, disc.currency_expected || match.currency)}
                        </span>
                      )}
                      {disc.actual_amount_paise !== null && (
                        <span>
                          Actual: {formatMinorUnits(disc.actual_amount_paise, disc.currency_actual || match.currency)}
                        </span>
                      )}
                      {disc.date_offset_days !== null && (
                        <span>Date offset: {disc.date_offset_days} day(s)</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {match.duplicate_group_id && (
            <section className="drawer-section">
              <h3>Duplicate Group Information</h3>
              <div className="subcard subcard--danger">
                <div className="subcard-header">
                  <code>{match.duplicate_group_id}</code>
                  {duplicateGroup && (
                    <span className="tabular-nums">
                      {duplicateGroup.record_count} records
                    </span>
                  )}
                </div>
                {duplicateGroup ? (
                  <dl className="detail-kv-grid">
                    <div>
                      <dt>Source Type</dt>
                      <dd>{duplicateGroup.source_type}</dd>
                    </div>
                    <div>
                      <dt>Reason</dt>
                      <dd>{duplicateGroup.reason}</dd>
                    </div>
                    <div>
                      <dt>Record IDs</dt>
                      <dd className="mono-text">
                        {formatIdList(duplicateGroup.external_record_ids)}
                      </dd>
                    </div>
                    <div>
                      <dt>Amount</dt>
                      <dd className="tabular-nums">
                        {formatMinorUnits(
                          duplicateGroup.amount_minor_units,
                          duplicateGroup.currency,
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt>Counterparty</dt>
                      <dd>{duplicateGroup.counterparty_name || '—'}</dd>
                    </div>
                    <div>
                      <dt>Date</dt>
                      <dd>{duplicateGroup.transaction_date}</dd>
                    </div>
                  </dl>
                ) : (
                  <p className="muted-text">
                    Flagged under duplicate group {match.duplicate_group_id}.
                  </p>
                )}
              </div>
            </section>
          )}

          <section className="drawer-section">
            <h3>Candidate Scoring Breakdown</h3>
            {match.candidate_details.length === 0 ? (
              <p className="muted-text">
                No candidate pair scoring records apply to this outcome.
              </p>
            ) : (
              <div className="stack-list">
                {match.candidate_details.map((cand, idx) => (
                  <div
                    key={`${cand.left_external_id}-${cand.right_external_id}-${idx}`}
                    className="subcard"
                  >
                    <div className="subcard-header">
                      <span className="mono-text">
                        {cand.left_source_type}: <strong>{cand.left_external_id}</strong> ↔{' '}
                        {cand.right_source_type}: <strong>{cand.right_external_id}</strong>
                      </span>
                      <span className="tabular-nums score-total">
                        Score: {formatConfidenceScore(cand.total_score)}
                      </span>
                    </div>

                    <div className="subcard-meta">
                      <span>Amount diff: {formatSignedMinorUnits(cand.amount_difference_paise, match.currency)}</span>
                      <span>Date diff: {cand.date_difference_days} day(s)</span>
                      <span>Ref match: {cand.reference_matched ? 'Yes' : 'No'}</span>
                      <span>Eligible: {cand.eligible ? 'Yes' : 'No'}</span>
                    </div>

                    {cand.disqualifiers.length > 0 && (
                      <div className="disqualifier-box">
                        <strong>Disqualifiers:</strong> {cand.disqualifiers.join('; ')}
                      </div>
                    )}

                    {cand.components.length > 0 && (
                      <div className="components-list">
                        {cand.components.map((comp) => {
                          const pts = Number(comp.points)
                          const maxPts = Number(comp.max_points)
                          const pct =
                            maxPts > 0 && !Number.isNaN(pts)
                              ? Math.max(0, Math.min(100, (pts / maxPts) * 100))
                              : 0
                          return (
                            <div key={comp.name} className="component-row">
                              <div className="component-top">
                                <span className="component-name">
                                  {comp.name.replace(/_/g, ' ')}
                                </span>
                                <span className="component-pts tabular-nums">
                                  {comp.points} / {comp.max_points}
                                </span>
                              </div>
                              <div className="progress-track" aria-hidden="true">
                                <div
                                  className="progress-fill"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                              <p className="component-reason">{comp.reason}</p>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </aside>
    </div>
  )
}
