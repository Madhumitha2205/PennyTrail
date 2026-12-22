export type ReconciliationStatus =
  | 'matched_exact'
  | 'split_matched'
  | 'partially_paid'
  | 'matched_with_discrepancy'
  | 'missing_bank_transaction'
  | 'missing_payment'
  | 'ambiguous'
  | 'currency_mismatch'
  | 'duplicate'
  | 'unmatched_invoice'
  | 'unmatched_payment'
  | 'orphan_bank_transaction'

export interface ScoreComponent {
  name: string
  points: string
  max_points: string
  reason: string
}

export interface CandidateMatch {
  left_external_id: string
  right_external_id: string
  left_source_type: string
  right_source_type: string
  total_score: string
  eligible: boolean
  currency_compatible: boolean
  is_amount_exact: boolean
  is_within_discrepancy_tolerance: boolean
  is_partial_amount: boolean
  amount_difference_paise: number
  date_difference_days: number
  reference_matched: boolean
  reference_conflict: boolean
  disqualifiers: string[]
  reasons: string[]
  components: ScoreComponent[]
}

export interface DiscrepancyDetail {
  kind: string
  description: string
  expected_amount_paise: number | null
  actual_amount_paise: number | null
  difference_paise: number | null
  currency_expected: string | null
  currency_actual: string | null
  date_offset_days: number | null
}

export interface ReconciliationMatch {
  match_id: string
  status: ReconciliationStatus | string
  invoice_ids: string[]
  payment_ids: string[]
  bank_transaction_ids: string[]
  invoice_amount_paise: number | null
  payment_amount_paise: number | null
  bank_amount_paise: number | null
  remaining_amount_paise: number | null
  currency: string | null
  confidence_score: string | null
  explanations: string[]
  candidate_details: CandidateMatch[]
  discrepancies: DiscrepancyDetail[]
  duplicate_group_id: string | null
}

export interface ReconciliationSummary {
  total_invoices: number
  total_payments: number
  total_bank_transactions: number
  total_records: number
  matched_count: number
  unmatched_count: number
  discrepancy_count: number
  status_counts: Record<string, number>
}

export interface DuplicateGroupSummary {
  group_id: string
  source_type: string
  reason: string
  record_count: number
  external_record_ids: string[]
  reference_number: string | null
  counterparty_name: string | null
  transaction_date: string
  amount_minor_units: number
  currency: string
}

export interface DuplicateSummary {
  duplicate_group_count: number
  flagged_record_count: number
  repeat_occurrence_count: number
  groups: DuplicateGroupSummary[]
}

export interface ReconciliationResultsResponse {
  run_id: string
  status: string
  completed_at: string | null
  summary: ReconciliationSummary
  duplicate_detection: DuplicateSummary
  total_matches: number
  limit: number
  offset: number
  matches: ReconciliationMatch[]
}

export interface RunListItem {
  id: string
  created_at: string
  completed_at: string | null
  status: string
  invoice_count: number | null
  payment_count: number | null
  bank_transaction_count: number | null
  total_records: number | null
  matched_count: number | null
  unmatched_count: number | null
  discrepancy_count: number | null
  notes: string | null
}
