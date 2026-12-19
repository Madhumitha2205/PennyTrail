"""Non-destructive duplicate detection for normalized financial records."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Protocol, Sequence


class DeduplicatableRecord(Protocol):
    """Structural protocol for records evaluated by duplicate detection."""

    source_type: str
    external_record_id: str
    counterparty_name: str | None
    reference_number: str | None
    transaction_date: date
    amount_minor_units: int
    currency: str


@dataclass(frozen=True)
class DuplicateFlag:
    """Duplicate status attached to an individual record without removing it."""

    is_duplicate: bool
    is_repeat_occurrence: bool
    duplicate_group_id: str | None
    duplicate_group_size: int
    occurrence_number: int
    reason: str | None
    group_external_record_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Convert flag metadata into a JSON-serializable dictionary."""
        return {
            "is_duplicate": self.is_duplicate,
            "is_repeat_occurrence": self.is_repeat_occurrence,
            "duplicate_group_id": self.duplicate_group_id,
            "duplicate_group_size": self.duplicate_group_size,
            "occurrence_number": self.occurrence_number,
            "reason": self.reason,
            "group_external_record_ids": list(self.group_external_record_ids),
        }


@dataclass(frozen=True)
class DuplicateGroupSummary:
    """Summary of a single detected duplicate group."""

    group_id: str
    source_type: str
    reason: str
    record_count: int
    external_record_ids: tuple[str, ...]
    reference_number: str | None
    counterparty_name: str | None
    transaction_date: str
    amount_minor_units: int
    currency: str

    def to_dict(self) -> dict[str, Any]:
        """Convert group summary into a JSON-serializable dictionary."""
        payload = asdict(self)
        payload["external_record_ids"] = list(self.external_record_ids)
        return payload


@dataclass(frozen=True)
class DuplicateDetectionResult:
    """Full output of non-destructive duplicate detection across a batch."""

    flags_by_index: tuple[DuplicateFlag, ...]
    groups: tuple[DuplicateGroupSummary, ...]
    duplicate_group_count: int
    flagged_record_count: int
    repeat_occurrence_count: int

    def to_metadata_dict(self) -> dict[str, Any]:
        """Serialize batch-level duplicate metrics and groups for run_metadata."""
        return {
            "duplicate_group_count": self.duplicate_group_count,
            "flagged_record_count": self.flagged_record_count,
            "repeat_occurrence_count": self.repeat_occurrence_count,
            "groups": [group.to_dict() for group in self.groups],
        }


def _content_fingerprint(record: DeduplicatableRecord) -> tuple[Any, ...] | None:
    """Build a normalized content key for detecting duplicate entries with distinct IDs."""
    if record.reference_number is not None:
        return (
            "REF",
            record.source_type,
            record.reference_number,
            record.transaction_date,
            record.amount_minor_units,
            record.currency,
        )
    if record.counterparty_name is not None:
        return (
            "CP",
            record.source_type,
            record.counterparty_name,
            record.transaction_date,
            record.amount_minor_units,
            record.currency,
        )
    return None


def detect_duplicates(records: Sequence[DeduplicatableRecord]) -> DuplicateDetectionResult:
    """Detect duplicate records within each source_type without deleting or discarding rows.

    Two records of the same ``source_type`` are grouped as duplicates when they share:
    1. The same normalized ``external_record_id`` (exact replay), or
    2. The same normalized content fingerprint (reference/counterparty, date, integer
       minor-unit amount, and currency).
    """
    if not records:
        return DuplicateDetectionResult(
            flags_by_index=(),
            groups=(),
            duplicate_group_count=0,
            flagged_record_count=0,
            repeat_occurrence_count=0,
        )

    parent = list(range(len(records)))

    def find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    by_external_id: dict[tuple[str, str], list[int]] = defaultdict(list)
    by_content: dict[tuple[Any, ...], list[int]] = defaultdict(list)

    for idx, record in enumerate(records):
        ext_key = (record.source_type, record.external_record_id.strip().upper())
        by_external_id[ext_key].append(idx)

        fp = _content_fingerprint(record)
        if fp is not None:
            by_content[fp].append(idx)

    ext_matched_indices: set[int] = set()
    content_matched_indices: set[int] = set()

    for group_indices in by_external_id.values():
        if len(group_indices) >= 2:
            ext_matched_indices.update(group_indices)
            first = group_indices[0]
            for other in group_indices[1:]:
                union(first, other)

    for group_indices in by_content.values():
        if len(group_indices) >= 2:
            content_matched_indices.update(group_indices)
            first = group_indices[0]
            for other in group_indices[1:]:
                union(first, other)

    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(len(records)):
        components[find(idx)].append(idx)

    flags: list[DuplicateFlag | None] = [None] * len(records)
    group_summaries: list[DuplicateGroupSummary] = []
    source_group_counters: dict[str, int] = defaultdict(int)

    for root in sorted(components.keys()):
        member_indices = components[root]
        if len(member_indices) == 1:
            idx = member_indices[0]
            flags[idx] = DuplicateFlag(
                is_duplicate=False,
                is_repeat_occurrence=False,
                duplicate_group_id=None,
                duplicate_group_size=1,
                occurrence_number=1,
                reason=None,
                group_external_record_ids=(),
            )
            continue

        first_record = records[member_indices[0]]
        source_type = first_record.source_type
        source_group_counters[source_type] += 1
        group_id = f"dup-{source_type}-{source_group_counters[source_type]:04d}"

        has_ext = any(idx in ext_matched_indices for idx in member_indices)
        has_content = any(idx in content_matched_indices for idx in member_indices)
        if has_ext and has_content:
            reason = "identical_external_id_and_content"
        elif has_ext:
            reason = "identical_external_record_id"
        else:
            reason = "identical_content_fingerprint"

        ext_ids = tuple(records[idx].external_record_id for idx in member_indices)
        group_size = len(member_indices)

        for occ_num, idx in enumerate(member_indices, start=1):
            flags[idx] = DuplicateFlag(
                is_duplicate=True,
                is_repeat_occurrence=occ_num > 1,
                duplicate_group_id=group_id,
                duplicate_group_size=group_size,
                occurrence_number=occ_num,
                reason=reason,
                group_external_record_ids=ext_ids,
            )

        group_summaries.append(
            DuplicateGroupSummary(
                group_id=group_id,
                source_type=source_type,
                reason=reason,
                record_count=group_size,
                external_record_ids=ext_ids,
                reference_number=first_record.reference_number,
                counterparty_name=first_record.counterparty_name,
                transaction_date=first_record.transaction_date.isoformat(),
                amount_minor_units=first_record.amount_minor_units,
                currency=first_record.currency,
            )
        )

    final_flags = tuple(flag for flag in flags if flag is not None)
    flagged_count = sum(g.record_count for g in group_summaries)
    repeat_count = flagged_count - len(group_summaries)

    return DuplicateDetectionResult(
        flags_by_index=final_flags,
        groups=tuple(group_summaries),
        duplicate_group_count=len(group_summaries),
        flagged_record_count=flagged_count,
        repeat_occurrence_count=repeat_count,
    )
