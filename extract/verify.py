"""extract/verify.py — cell-context verify gate (Packet 3A)"""

from dataclasses import dataclass
from decimal import Decimal
import json
import re
from typing import Literal, Sequence, Optional

NARRATIVE_CONTEXT_CHARS: int = 300


@dataclass(frozen=True)
class ParsedValue:
    magnitude: Decimal
    scale: Decimal
    has_scale_word: bool
    currency: Optional[str]  # "INR" | "USD" | None
    percent: bool
    raw: str


_CURRENCY_PATTERNS = [
    (re.compile(r'₹|\bINR\b|\bRS\.?\b', re.IGNORECASE), "INR"),
    (re.compile(r'\$|\bUSD\b', re.IGNORECASE), "USD"),
]

_SCALE_PATTERN = re.compile(
    r'\b(crores?|lakhs?|thousands?|millions?|mn|billions?|bn)\b', re.IGNORECASE
)

_SCALE_MAP = {
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "thousand": Decimal("1000"),
    "thousands": Decimal("1000"),
    "million": Decimal("1000000"),
    "millions": Decimal("1000000"),
    "mn": Decimal("1000000"),
    "billion": Decimal("1000000000"),
    "billions": Decimal("1000000000"),
    "bn": Decimal("1000000000"),
}


def parse_value(raw: str) -> ParsedValue | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None

    is_negative = False
    paren_match = re.match(r'^\s*\(\s*(.*?)\s*\)\s*$', s)
    if paren_match:
        is_negative = True
        s = paren_match.group(1).strip()

    if s.startswith('-'):
        is_negative = not is_negative
        s = s[1:].strip()
    elif s.startswith('+'):
        s = s[1:].strip()

    currency = None
    for pattern, curr in _CURRENCY_PATTERNS:
        if pattern.search(s):
            currency = curr
            s = pattern.sub(' ', s)
            break

    percent = False
    if '%' in s:
        percent = True
        s = s.replace('%', ' ')

    has_scale_word = False
    scale = Decimal("1")
    scale_match = _SCALE_PATTERN.search(s)
    if scale_match:
        scale_word = scale_match.group(1).lower()
        if scale_word in _SCALE_MAP:
            has_scale_word = True
            scale = _SCALE_MAP[scale_word]
            s = _SCALE_PATTERN.sub(' ', s)

    num_match = re.search(r'[+-]?\d+(?:,\d+)*(?:\.\d+)?', s)
    if not num_match:
        return None

    num_str = num_match.group(0).replace(',', '')
    if num_str.startswith('-'):
        is_negative = not is_negative
        num_str = num_str[1:]
    elif num_str.startswith('+'):
        num_str = num_str[1:]

    try:
        magnitude = Decimal(num_str)
    except Exception:
        return None

    if is_negative:
        magnitude = -magnitude

    return ParsedValue(
        magnitude=magnitude,
        scale=scale,
        has_scale_word=has_scale_word,
        currency=currency,
        percent=percent,
        raw=raw,
    )


def values_equivalent(a: str | ParsedValue, b: str | ParsedValue) -> bool:
    pa = a if isinstance(a, ParsedValue) else parse_value(a)
    pb = b if isinstance(b, ParsedValue) else parse_value(b)

    if pa is None or pb is None:
        return False

    if pa.currency is not None and pb.currency is not None and pa.currency != pb.currency:
        return False

    val_a = pa.magnitude * pa.scale
    val_b = pb.magnitude * pb.scale

    if val_a == val_b:
        return True

    if (pa.has_scale_word != pb.has_scale_word) and (pa.magnitude == pb.magnitude):
        return True

    return False


def normalize_label(s: str) -> str:
    s = s.casefold()
    s = re.sub(r'[^\w\s]|_', ' ', s)
    s = re.sub(r'\b(?:tons?|tonnes?)\b', 'tonne', s)
    return ' '.join(s.split())


def labels_match(variant: str, label: str) -> bool:
    variant_norm = normalize_label(variant)
    label_norm = normalize_label(label)
    if not variant_norm:
        return False
    v_tokens = set(variant_norm.split())
    l_tokens = set(label_norm.split())
    return v_tokens.issubset(l_tokens)


def headers_match(variant: str, header: str) -> bool:
    """Column matching is normalized EQUALITY, not token-subset (Decision 41).

    A header that is a superset of the variant ('Q4 FY26' vs 'FY26') denotes a
    DIFFERENT period, unlike row labels where extra tokens are decoration.
    Normalization still strips punctuation/footnote marks ('FY26*' == 'FY26').
    """
    v = normalize_label(variant)
    if not v:
        return False
    return v == normalize_label(header)


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[str]]


def tables_from_json(table_json: str | None) -> list[Table]:
    if not table_json:
        return []
    try:
        data = json.loads(table_json)
    except Exception:
        return []
    if not isinstance(data, list):
        return []

    tables: list[Table] = []
    for item in data:
        if not isinstance(item, list) or len(item) == 0:
            continue

        max_cols = 0
        for r in item:
            if isinstance(r, list) and len(r) > max_cols:
                max_cols = len(r)

        if max_cols == 0:
            continue

        raw_headers = item[0] if isinstance(item[0], list) else []
        headers = [str(x) if x is not None else "" for x in raw_headers]
        if len(headers) < max_cols:
            headers.extend([""] * (max_cols - len(headers)))

        rows: list[list[str]] = []
        for r in item[1:]:
            raw_row = r if isinstance(r, list) else []
            row = [str(x) if x is not None else "" for x in raw_row]
            if len(row) < max_cols:
                row.extend([""] * (max_cols - len(row)))
            rows.append(row)

        tables.append(Table(headers=headers, rows=rows))

    return tables


@dataclass(frozen=True)
class CellMatch:
    table_index: int
    row_index: int
    col_index: int
    row_label: str
    col_header: str
    cell_text: str


def find_in_tables(value: str, tables: Sequence[Table]) -> list[CellMatch]:
    matches: list[CellMatch] = []
    for t_idx, table in enumerate(tables):
        headers = table.headers
        for r_idx, row in enumerate(table.rows):
            if not row:
                continue
            row_label = row[0]
            
            row_candidates = []
            
            # 1. Exact-position pairs
            for c_idx in range(1, len(row)):
                cell_text = row[c_idx]
                col_header = headers[c_idx] if c_idx < len(headers) else ""
                row_candidates.append((c_idx, col_header, cell_text))
                
            # 2. Compacted pairs
            H = []
            for j, h in enumerate(headers):
                if h.strip() != "":
                    H.append((j, h))
            R = []
            for c, val in enumerate(row):
                if val.strip() != "":
                    R.append((c, val))
            
            if len(R) == len(H) and len(H) > 1:
                for (c, cell), (j, hdr) in zip(R, H):
                    if c >= 1:
                        exact_hdr = headers[c] if c < len(headers) else ""
                        if not exact_hdr.strip():
                            row_candidates.append((c, hdr, cell))
            
            # Deduplicate preserving scan order
            seen = set()
            deduped = []
            for triple in row_candidates:
                if triple not in seen:
                    seen.add(triple)
                    deduped.append(triple)
                    
            for c_idx, col_header, cell_text in deduped:
                if values_equivalent(value, cell_text):
                    matches.append(
                        CellMatch(
                            table_index=t_idx,
                            row_index=r_idx,
                            col_index=c_idx,
                            row_label=row_label,
                            col_header=col_header,
                            cell_text=cell_text,
                        )
                    )
    return matches


@dataclass(frozen=True)
class VerifySpec:
    value: str
    row_label_variants: tuple[str, ...]
    col_header_variants: tuple[str, ...]


@dataclass(frozen=True)
class VerifyResult:
    passed: bool
    mode: Literal["table", "narrative", "none"]
    source_string: str | None
    matched_row_label: str | None
    matched_col_header: str | None
    fail_reason: str | None


_PERIOD_TOKEN = re.compile(r'\bQ[1-4]\b|\bFY\d{2}\b', re.IGNORECASE)


def _window_periods(text: str) -> set[str]:
    return {m.group(0).upper() for m in _PERIOD_TOKEN.finditer(text or "")}


_NARRATIVE_NUM_PATTERN = re.compile(
    r'\(?\s*(?:[\$\u20b9]|USD|INR|Rs\.?|RS)?\s*\d+(?:,\d+)*(?:\.\d+)?\s*(?:%|\b(?:crore|crores|lakh|lakhs|thousand|thousands|million|millions|mn|billion|billions|bn)\b)*\s*\)?',
    re.IGNORECASE
)


def verify_cell(spec: VerifySpec, page_text: str, tables: Sequence[Table]) -> VerifyResult:
    # 1. Table mode
    all_table_matches = find_in_tables(spec.value, tables)
    table_value_found = len(all_table_matches) > 0
    table_row_matched = False

    for match in all_table_matches:
        row_ok = any(labels_match(v, match.row_label) for v in spec.row_label_variants)
        if row_ok:
            table_row_matched = True
            col_ok = (spec.col_header_variants == ()) or any(
                headers_match(h, match.col_header) for h in spec.col_header_variants
            )
            if col_ok:
                return VerifyResult(
                    passed=True,
                    mode="table",
                    source_string=match.cell_text,
                    matched_row_label=match.row_label,
                    matched_col_header=match.col_header,
                    fail_reason=None,
                )

    # 2. Narrative mode (only if no table cell passes)
    narrative_value_found = False
    narrative_period_ambiguous = False

    if page_text:
        # Find all occurrences matching spec.value in page_text
        for m in _NARRATIVE_NUM_PATTERN.finditer(page_text):
            start_idx, end_idx = m.span()
            matched_str = m.group(0)
            
            # Check sign prefix immediately before digits or currency in the match
            core_match = re.search(r'(?:[\$\u20b9]|USD|INR|Rs\.?|RS)?\s*\d', matched_str, re.IGNORECASE)
            if core_match:
                core_start_in_page = start_idx + core_match.start()
                if core_start_in_page > 0:
                    possible_sign = page_text[core_start_in_page - 1]
                    if possible_sign in ('+', '-'):
                        if page_text[core_start_in_page].isdigit():
                            char_before = page_text[core_start_in_page - 2] if core_start_in_page > 1 else None
                            if char_before is None or char_before.isspace() or char_before in ('(', '₹', '$'):
                                start_idx = core_start_in_page - 1
                                matched_str = page_text[start_idx:end_idx]
            
            candidate_str = matched_str
            if values_equivalent(spec.value, candidate_str):
                narrative_value_found = True
                w_start = max(0, start_idx - NARRATIVE_CONTEXT_CHARS)
                w_end = min(len(page_text), end_idx + NARRATIVE_CONTEXT_CHARS)
                window_text = page_text[w_start:w_end]

                window_tokens = set(normalize_label(window_text).split())

                row_var_matched = None
                for v in spec.row_label_variants:
                    v_tokens = set(normalize_label(v).split())
                    if v_tokens and v_tokens.issubset(window_tokens):
                        row_var_matched = v
                        break

                if row_var_matched is not None:
                    if spec.col_header_variants == ():
                        return VerifyResult(
                            passed=True,
                            mode="narrative",
                            source_string=window_text,
                            matched_row_label=row_var_matched,
                            matched_col_header=None,
                            fail_reason=None,
                        )
                    else:
                        col_var_matched = None
                        for h in spec.col_header_variants:
                            h_tokens = set(normalize_label(h).split())
                            if h_tokens and h_tokens.issubset(window_tokens):
                                col_var_matched = h
                                break

                        if col_var_matched is not None:
                            extra = _window_periods(window_text) - _window_periods(col_var_matched)
                            if len(extra) > 1:
                                narrative_period_ambiguous = True  # >1 period beyond requested -> refuse
                                # do NOT return; continue scanning for a cleaner occurrence
                            else:
                                return VerifyResult(
                                    passed=True,
                                    mode="narrative",
                                    source_string=window_text,
                                    matched_row_label=row_var_matched,
                                    matched_col_header=col_var_matched,
                                    fail_reason=None,
                                )
                        else:
                            narrative_period_ambiguous = True

    # 3. Failure mode
    if not table_value_found and not narrative_value_found:
        fail_reason = "value_not_on_page"
    elif table_row_matched:
        fail_reason = "value_found_wrong_column"
    elif table_value_found:
        fail_reason = "value_found_wrong_row"
    elif narrative_period_ambiguous:
        fail_reason = "period_ambiguous"
    elif narrative_value_found:
        fail_reason = "label_not_near_value"
    else:
        fail_reason = "value_not_on_page"

    return VerifyResult(
        passed=False,
        mode="none",
        source_string=None,
        matched_row_label=None,
        matched_col_header=None,
        fail_reason=fail_reason,
    )


def verify_snippet(spec: VerifySpec, page_text: str, table_json: str | None) -> VerifyResult:
    tables = tables_from_json(table_json)
    return verify_cell(spec, page_text, tables)
