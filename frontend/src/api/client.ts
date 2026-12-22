import type {
  ReconciliationResultsResponse,
  RunListItem,
} from '../types/reconciliation'

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function parseErrorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: { message?: string } | string
      message?: string
    }
    if (typeof body?.detail === 'string') {
      return body.detail
    }
    if (body?.detail && typeof body.detail === 'object' && body.detail.message) {
      return body.detail.message
    }
    if (body?.message) {
      return body.message
    }
  } catch {
    // Ignore JSON parse errors and fall back to HTTP status text
  }
  return `Request failed with HTTP ${response.status}${response.statusText ? ` (${response.statusText})` : ''}`
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.headers ?? {}),
    },
  })

  if (!response.ok) {
    const message = await parseErrorMessage(response)
    throw new ApiError(response.status, message)
  }

  return (await response.json()) as T
}

export interface FetchResultsParams {
  status?: string
  search?: string
  limit?: number
  offset?: number
}

export async function checkHealth(): Promise<{ status: string }> {
  return requestJson<{ status: string }>('/health')
}

export async function fetchRuns(limit = 25): Promise<RunListItem[]> {
  return requestJson<RunListItem[]>(`/runs?limit=${encodeURIComponent(String(limit))}`)
}

export async function fetchRunResults(
  runId: string,
  params: FetchResultsParams = {},
): Promise<ReconciliationResultsResponse> {
  const query = new URLSearchParams()
  if (params.status) {
    query.set('status', params.status)
  }
  if (params.search && params.search.trim()) {
    query.set('search', params.search.trim())
  }
  if (params.limit !== undefined) {
    query.set('limit', String(params.limit))
  }
  if (params.offset !== undefined) {
    query.set('offset', String(params.offset))
  }
  const qs = query.toString()
  return requestJson<ReconciliationResultsResponse>(
    `/runs/${encodeURIComponent(runId)}/results${qs ? `?${qs}` : ''}`,
  )
}

export async function triggerReconciliation(runId: string): Promise<void> {
  await requestJson<unknown>(`/runs/${encodeURIComponent(runId)}/reconcile`, {
    method: 'POST',
  })
}

export { API_BASE_URL }
