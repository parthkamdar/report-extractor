from typing import Sequence

def best_window(
    text: str,
    terms: Sequence[str],
    *,
    window_chars: int = 1200,
) -> str:
    """
    Find the window_chars-wide substring of text that is densest in case-insensitive term occurrences.
    Ties resolve to the earliest window.
    """
    n = len(text)
    if n <= window_chars:
        return text

    stride = max(1, window_chars // 4)
    positions = []
    pos = 0
    while pos + window_chars <= n:
        positions.append(pos)
        pos += stride

    # Ensure a final window flush against the tail is included
    final_pos = n - window_chars
    if not positions or positions[-1] != final_pos:
        positions.append(final_pos)

    best_pos = positions[0]
    max_score = -1

    # Prepare lowercased terms for case-insensitive counting
    terms_lower = [t.lower() for t in terms]

    for p in positions:
        sub = text[p : p + window_chars]
        sub_lower = sub.lower()
        
        # Count total occurrences of all terms in the window
        score = sum(sub_lower.count(t) for t in terms_lower)
        
        if score > max_score:
            max_score = score
            best_pos = p

    return text[best_pos : best_pos + window_chars]
