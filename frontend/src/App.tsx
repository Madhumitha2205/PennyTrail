import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ApiError,
  checkHealth,
  fetchRunResults,
  fetchRuns,
  triggerReconciliation,
} from './api/client'
import { MatchDetailDrawer } from './components/MatchDetailDrawer'
import { ResultsTable } from './components/ResultsTable'
import { SummaryOverview } from './components/SummaryOverview'
import type {
  ReconciliationMatch,
  ReconciliationResultsResponse,
  RunListItem,
} from './types/reconciliation'
import { formatDateTime, getStatusMeta } from './utils/format'
import './App.css'

const STATUS_OPTIONS = [
  'matched_exact',
  'split_matched',
  'partially_paid',
  'matched_with_discrepancy',
  'missing_bank_transaction',
  'missing_payment',
  'ambiguous',
  'currency_mismatch',
  'duplicate',
  'unmatched_invoice',
  'unmatched_payment',
  'orphan_bank_transaction',
]

function getInitialRunIdFromUrl(): string {
  const params = new URLSearchParams(window.location.search)
  return params.get('runId')?.trim() || ''
}

function App() {
  const [healthStatus, setHealthStatus] = useState<'checking' | 'ok' | 'error'>('checking')
  const [runs, setRuns] = useState<RunListItem[]>([])
  const [runsLoading, setRunsLoading] = useState(true)
  const [runsError, setRunsError] = useState<string | null>(null)

  const [selectedRunId, setSelectedRunId] = useState<string>(getInitialRunIdFromUrl)
  const [runIdInput, setRunIdInput] = useState<string>(getInitialRunIdFromUrl)

  const [statusFilter, setStatusFilter] = useState<string>('')
  const [searchInput, setSearchInput] = useState<string>('')
  const [debouncedSearch, setDebouncedSearch] = useState<string>('')
  const [limit, setLimit] = useState<number>(50)
  const [offset, setOffset] = useState<number>(0)

  const [results, setResults] = useState<ReconciliationResultsResponse | null>(null)
  const [resultsLoading, setResultsLoading] = useState<boolean>(false)
  const [resultsError, setResultsError] = useState<{ status?: number; message: string } | null>(
    null,
  )
  const [reconciling, setReconciling] = useState<boolean>(false)
  const [selectedMatch, setSelectedMatch] = useState<ReconciliationMatch | null>(null)
  const [refreshToken, setRefreshToken] = useState<number>(0)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput)
      setOffset(0)
    }, 250)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const loadRunsAndHealth = useCallback(async () => {
    setRunsLoading(true)
    setRunsError(null)
    try {
      const [health, runList] = await Promise.all([checkHealth(), fetchRuns(25)])
      setHealthStatus(health.status === 'ok' ? 'ok' : 'error')
      setRuns(runList)
      setSelectedRunId((prev) => {
        if (prev) return prev
        const preferred =
          runList.find((r) => r.status === 'completed') ?? runList[0]
        if (preferred) {
          setRunIdInput(preferred.id)
          return preferred.id
        }
        return ''
      })
    } catch (err) {
      setHealthStatus('error')
      const message =
        err instanceof Error ? err.message : 'Unable to connect to PennyTrail backend.'
      setRunsError(message)
    } finally {
      setRunsLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadRunsAndHealth()
  }, [loadRunsAndHealth])

  useEffect(() => {
    if (!selectedRunId) {
      setResults(null)
      setResultsError(null)
      return
    }

    let cancelled = false
    async function loadResults() {
      setResultsLoading(true)
      setResultsError(null)
      try {
        const data = await fetchRunResults(selectedRunId, {
          status: statusFilter || undefined,
          search: debouncedSearch || undefined,
          limit,
          offset,
        })
        if (!cancelled) {
          setResults(data)
        }
      } catch (err) {
        if (!cancelled) {
          setResults(null)
          if (err instanceof ApiError) {
            setResultsError({ status: err.status, message: err.message })
          } else {
            setResultsError({
              message:
                err instanceof Error
                  ? err.message
                  : 'Failed to load reconciliation results.',
            })
          }
        }
      } finally {
        if (!cancelled) {
          setResultsLoading(false)
        }
      }
    }

    void loadResults()
    return () => {
      cancelled = true
    }
  }, [selectedRunId, statusFilter, debouncedSearch, limit, offset, refreshToken])

  const handleSelectRun = (nextRunId: string) => {
    const trimmed = nextRunId.trim()
    setSelectedRunId(trimmed)
    setRunIdInput(trimmed)
    setOffset(0)
    setSelectedMatch(null)
  }

  const handleManualRunSubmit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!runIdInput.trim()) return
    handleSelectRun(runIdInput)
  }

  const handleClearFilters = () => {
    setStatusFilter('')
    setSearchInput('')
    setDebouncedSearch('')
    setOffset(0)
  }

  const handleRefresh = () => {
    void loadRunsAndHealth()
    setRefreshToken((n) => n + 1)
  }

  const handleRunReconciliation = async () => {
    if (!selectedRunId) return
    setReconciling(true)
    setResultsError(null)
    try {
      await triggerReconciliation(selectedRunId)
      await loadRunsAndHealth()
      setRefreshToken((n) => n + 1)
    } catch (err) {
      setResultsError({
        status: err instanceof ApiError ? err.status : undefined,
        message:
          err instanceof Error ? err.message : 'Failed to execute reconciliation.',
      })
    } finally {
      setReconciling(false)
    }
  }

  const hasActiveFilters = Boolean(statusFilter || debouncedSearch.trim())

  const statusDropdownOptions = useMemo(() => {
    const counts = results?.summary.status_counts ?? {}
    return STATUS_OPTIONS.map((key) => ({
      value: key,
      label: getStatusMeta(key).label,
      count: counts[key],
    }))
  }, [results])

  return (
    <div className="app-shell">
      <header className="top-header">
        <div className="brand-block">
          <div className="brand-mark" aria-hidden="true">
            PT
          </div>
          <div>
            <h1 className="brand-title">PennyTrail</h1>
            <p className="brand-subtitle">Finance Reconciliation Operations</p>
          </div>
        </div>

        <div className="header-controls">
          <div
            className={`health-indicator health-indicator--${healthStatus}`}
            role="status"
            aria-live="polite"
          >
            <span className="health-dot" aria-hidden="true" />
            <span>
              {healthStatus === 'ok'
                ? 'API Connected'
                : healthStatus === 'checking'
                  ? 'Checking API...'
                  : 'API Unreachable'}
            </span>
          </div>

          <button
            type="button"
            className="btn btn--secondary"
            onClick={handleRefresh}
            disabled={runsLoading || resultsLoading}
          >
            Refresh
          </button>
        </div>
      </header>

      <main className="main-content">
        <section className="run-selector-card" aria-label="Select reconciliation run">
          <div className="run-selector-group">
            <label htmlFor="run-select" className="field-label">
              Recent Runs
            </label>
            <select
              id="run-select"
              className="text-input"
              value={runs.some((r) => r.id === selectedRunId) ? selectedRunId : ''}
              onChange={(e) => handleSelectRun(e.target.value)}
              disabled={runsLoading || runs.length === 0}
            >
              {runs.length === 0 ? (
                <option value="">
                  {runsLoading ? 'Loading runs...' : 'No runs found'}
                </option>
              ) : (
                <>
                  {!runs.some((r) => r.id === selectedRunId) && (
                    <option value="">Select a recent run...</option>
                  )}
                  {runs.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.id.slice(0, 8)}... — {getStatusMeta(run.status).label} (
                      {run.total_records ?? 0} records, {formatDateTime(run.created_at)})
                    </option>
                  ))}
                </>
              )}
            </select>
          </div>

          <form className="run-id-form" onSubmit={handleManualRunSubmit}>
            <label htmlFor="run-id-input" className="field-label">
              Run ID
            </label>
            <div className="run-id-input-row">
              <input
                id="run-id-input"
                type="text"
                className="text-input mono-input"
                placeholder="Enter run UUID..."
                value={runIdInput}
                onChange={(e) => setRunIdInput(e.target.value)}
              />
              <button
                type="submit"
                className="btn btn--primary"
                disabled={!runIdInput.trim() || resultsLoading}
              >
                Load Run
              </button>
            </div>
          </form>
        </section>

        {runsError && (
          <div className="alert-banner alert-banner--danger" role="alert">
            <div>
              <strong>Backend connection error:</strong> {runsError}
            </div>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={handleRefresh}
            >
              Retry
            </button>
          </div>
        )}

        {resultsError && (
          <div className="alert-banner alert-banner--danger" role="alert">
            <div>
              <strong>
                {resultsError.status ? `Error ${resultsError.status}: ` : 'Error: '}
              </strong>
              {resultsError.message}
            </div>
            <div className="alert-actions">
              {resultsError.status === 409 && (
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={handleRunReconciliation}
                  disabled={reconciling}
                >
                  {reconciling ? 'Reconciling...' : 'Run Reconciliation'}
                </button>
              )}
              <button
                type="button"
                className="btn btn--secondary"
                onClick={handleRefresh}
              >
                Retry
              </button>
            </div>
          </div>
        )}

        {!selectedRunId && !runsLoading && !runsError && (
          <div className="empty-state">
            <h2>No reconciliation runs available</h2>
            <p>
              Ingest CSV datasets via <code>POST /ingest</code> and run reconciliation,
              or enter an existing run UUID above.
            </p>
          </div>
        )}

        {resultsLoading && !results && (
          <div className="loading-panel" role="status" aria-live="polite">
            <div className="spinner" aria-hidden="true" />
            <span>Loading reconciliation results...</span>
          </div>
        )}

        {results && (
          <>
            <SummaryOverview
              runId={results.run_id}
              runStatus={results.status}
              completedAt={results.completed_at}
              summary={results.summary}
              duplicateDetection={results.duplicate_detection}
              activeStatusFilter={statusFilter}
              onSelectStatusFilter={(nextStatus) => {
                setStatusFilter(nextStatus)
                setOffset(0)
              }}
            />

            <section className="toolbar-card" aria-label="Filter and search reconciliation results">
              <div className="toolbar-field toolbar-search">
                <label htmlFor="search-input" className="field-label">
                  Search Identifiers
                </label>
                <input
                  id="search-input"
                  type="search"
                  className="text-input"
                  placeholder="Search invoice, payment, bank txn, or match ID..."
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                />
              </div>

              <div className="toolbar-field">
                <label htmlFor="status-filter" className="field-label">
                  Reconciliation Status
                </label>
                <select
                  id="status-filter"
                  className="text-input"
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value)
                    setOffset(0)
                  }}
                >
                  <option value="">All statuses</option>
                  {statusDropdownOptions.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                      {opt.count !== undefined ? ` (${opt.count})` : ''}
                    </option>
                  ))}
                </select>
              </div>

              <div className="toolbar-field toolbar-page-size">
                <label htmlFor="page-size-select" className="field-label">
                  Rows per page
                </label>
                <select
                  id="page-size-select"
                  className="text-input"
                  value={limit}
                  onChange={(e) => {
                    setLimit(Number(e.target.value))
                    setOffset(0)
                  }}
                >
                  <option value={25}>25</option>
                  <option value={50}>50</option>
                  <option value={100}>100</option>
                </select>
              </div>

              <div className="toolbar-actions">
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={handleClearFilters}
                  disabled={!hasActiveFilters}
                >
                  Clear Filters
                </button>
              </div>
            </section>

            <ResultsTable
              matches={results.matches}
              totalMatches={results.total_matches}
              limit={results.limit}
              offset={results.offset}
              loading={resultsLoading}
              selectedMatchId={selectedMatch?.match_id ?? null}
              onSelectMatch={setSelectedMatch}
              onPageChange={(nextOffset) => setOffset(nextOffset)}
              onClearFilters={handleClearFilters}
              hasActiveFilters={hasActiveFilters}
            />
          </>
        )}
      </main>

      <MatchDetailDrawer
        match={selectedMatch}
        duplicateGroups={results?.duplicate_detection.groups ?? []}
        onClose={() => setSelectedMatch(null)}
      />
    </div>
  )
}

export default App
