# PennyTrail Synthetic Sample Data

Generated deterministically with `backend/scripts/generate_synthetic_data.py` using `--seed 42`.

All monetary amounts are stored as **integer minor units (paise for INR)** in `amount_minor_units` (for example, `125000` represents ₹1,250.00). No real financial or sensitive personal data is used.

## Files

- `invoices.csv` / `invoices.json`: 100 synthetic vendor invoices (`source_type = "invoice"`).
- `payments.csv` / `payments.json`: 100 synthetic payment ledger entries (`source_type = "payment"`).
- `bank_transactions.csv` / `bank_transactions.json`: 99 synthetic bank statement transactions (`source_type = "bank_transaction"`).
- `anomalies_manifest.json`: Machine-readable catalog of every intentionally planted anomaly and its record IDs.

## Regenerating

From the repository root:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\generate_synthetic_data.py --seed 42
```

## Planted Scenarios (100 Invoices + 2 Orphan Bank Entries)

| Category | Invoice Range / Records | Count | Description |
| --- | --- | ---: | --- |
| `exact_match` | `INV-2026-0001` – `INV-2026-0060` | 60 | Clean 1:1:1 matches across invoice, payment, and bank transaction. |
| `missing_payment` | `INV-2026-0061` – `INV-2026-0066` | 6 | 4 with invoice + bank transaction only; 2 unpaid invoices with no payment or bank entry. |
| `missing_bank_transaction` | `INV-2026-0067` – `INV-2026-0072` | 6 | Invoice and payment exist, but bank statement entry is missing. |
| `duplicate_record` | `INV-2026-0073` – `INV-2026-0077` | 5 | 3 duplicate payment entries (`-DUP`) and 2 duplicate bank transaction entries (`-DUP`). |
| `amount_discrepancy` | `INV-2026-0078` – `INV-2026-0083` | 6 | Fee/TDS shortfalls or bank settlement amount mismatches in minor units. |
| `partial_payment` | `INV-2026-0084` – `INV-2026-0089` | 6 | 3 split-installment invoices (60% + 40% = 100%) and 3 single 50% partial payments. |
| `different_reference_format` | `INV-2026-0090` – `INV-2026-0093` | 4 | Same reference formatted as `INV-2026-XXXX`, `INV/2026/XXXX`, and `INV2026XXXX`. |
| `counterparty_name_variation` | `INV-2026-0094` – `INV-2026-0097` | 4 | Casing differences, abbreviations (`Pvt Ltd` vs `Private Limited` / `P Ltd`), or minor typos. |
| `date_offset` | `INV-2026-0098` – `INV-2026-0100` | 3 | Payment date +2–4 days and bank settlement date +2–3 days later. |
| `orphan_bank_transaction` | `BNK-2026-ORPHAN-01`, `BNK-2026-ORPHAN-02` | 2 | Bank entries (fee and unreferenced receipt) with no invoice or payment. |
