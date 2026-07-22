#!/usr/bin/env python3
"""
Spike 1 harness — go/no-go test for the local-model Locate step.

Pipeline per question:
  parse PDF -> retrieve top-k candidate pages (keyword scoring)
  -> ask local model (Ollama) to locate the metric -> verbatim-verify
  -> score against ground truth.

Usage:
  python spike1.py --docs-dir docs --dry-run          # no model: test parsing + retrieval only
  python spike1.py --docs-dir docs --model nuextract  # full run against local Ollama
  python spike1.py --score-only results.json          # re-score a previous run

Requires: pip install pymupdf requests
"""

import argparse, json, re, sys, time
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    sys.exit("pip install pymupdf requests --break-system-packages (or in a venv)")

OLLAMA_URL = "http://localhost:11434/api/chat"
TOP_K_PAGES = 3
MAX_CHARS_PER_PAGE = 3500

STOPWORDS = {"of", "per", "the", "a", "an", "in", "from", "to", "and", "or", "full", "year"}

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "value": {"type": ["string", "null"]},
        "printed_label": {"type": ["string", "null"]},
        "page": {"type": ["integer", "null"]},
        "source_string": {"type": ["string", "null"]},
    },
    "required": ["found", "value", "printed_label", "page", "source_string"],
}

SYSTEM_PROMPT = (
    "You are a purely extractive data-location engine for financial documents. "
    "You will receive document pages (each marked [PAGE n]) and one requested metric. "
    "Rules, in order of priority:\n"
    "1. NEVER estimate, compute, infer, or guess a value. You may only report a number "
    "that is printed verbatim in the provided text AND whose printed label means the "
    "same thing as the requested metric.\n"
    "2. The metric must match in CONCEPT, SEGMENT and PERIOD. A number with the right "
    "units but a different concept (e.g. a carbon price per tonne when production cost "
    "per tonne was asked) is NOT a match. A number for the wrong quarter/year or wrong "
    "business segment is NOT a match.\n"
    "3. If no matching number exists in the provided pages, return found=false and null "
    "for all other fields. Returning nothing is correct and expected behaviour.\n"
    "4. source_string must be a short exact substring copied character-for-character "
    "from the page, containing the value.\n"
    "Respond only with JSON."
)


# ---------- parsing ----------

def load_pages(docs_dir: Path, gt: dict) -> dict:
    """doc_id -> list of page texts (index 0 = page 1)."""
    pages = {}
    for doc_id, fname in gt["documents"].items():
        path = docs_dir / fname
        if not path.exists():
            sys.exit(f"Missing document: {path} (rename your file to '{fname}')")
        doc = fitz.open(path)
        pages[doc_id] = [p.get_text() for p in doc]
        print(f"[parse] {doc_id}: {len(doc)} pages, {sum(len(t) for t in pages[doc_id]):,} chars")
    return pages


# ---------- retrieval (crude stand-in for Stage 3) ----------

def query_terms(q: dict) -> list:
    text = f"{q['metric']} {q['segment']} {q['period']}"
    terms = [t for t in re.findall(r"[A-Za-z0-9/]+", text.lower()) if t not in STOPWORDS]
    return terms


def retrieve(pages: list, q: dict, k: int = TOP_K_PAGES) -> list:
    """Return [(page_no_1indexed, text), ...] of top-k pages.
    Scoring: unigram counts + heavy bonus for consecutive-term phrases (bigrams)
    from the metric name. Phrase evidence is what keeps this alive on 460-page docs."""
    terms = query_terms(q)
    raw_tokens = re.findall(r"[A-Za-z0-9]+", q["metric"].lower().replace("/", " "))
    core_tokens = [t for t in raw_tokens if t not in STOPWORDS]
    bigrams = set(f"{a} {b}" for a, b in zip(raw_tokens, raw_tokens[1:]))
    bigrams |= set(f"{a} {b}" for a, b in zip(core_tokens, core_tokens[1:]))  # skips stopwords: 'ebitda tonne' matches 'EBITDA/tonne'
    trigrams = [f"{a} {b} {c}" for a, b, c in zip(raw_tokens, raw_tokens[1:], raw_tokens[2:])]
    scored = []
    for i, text in enumerate(pages):
        lt = " ".join(text.lower().replace("/", " ").split())
        score = sum(min(lt.count(t), 3) for t in terms)
        score += 8 * sum(min(lt.count(bg), 3) for bg in bigrams)
        score += 30 * sum(min(lt.count(tg), 3) for tg in trigrams)
        if score:
            scored.append((score, i))
    scored.sort(reverse=True)

    def window(text: str) -> str:
        """Excerpt centered on the keyword-dense region, not blindly the page start."""
        if len(text) <= MAX_CHARS_PER_PAGE:
            return text
        lt = " ".join(text.lower().replace("/", " ").split())
        pos = -1
        for probe in (list(trigrams) + sorted(bigrams) + terms):
            pos = lt.find(probe)
            if pos >= 0:
                break
        if pos < 0:
            return text[:MAX_CHARS_PER_PAGE]
        start = max(0, min(pos - 800, len(text) - MAX_CHARS_PER_PAGE))
        return text[start:start + MAX_CHARS_PER_PAGE]

    return [(i + 1, window(pages[i])) for _, i in scored[:k]]


# ---------- model call ----------

def ask_model(model: str, q: dict, candidates: list) -> dict:
    import requests
    context = "\n\n".join(f"[PAGE {n}]\n{t}" for n, t in candidates)
    user = (
        f"{context}\n\n---\n"
        f"Requested metric: {q['metric']}\n"
        f"Segment: {q['segment']}\n"
        f"Period: {q['period']}\n"
        "Locate this exact metric. If it is not present for this segment and period, return found=false."
    )
    body = {
        "model": model,
        "stream": False,
        "format": RESPONSE_SCHEMA,
        "think": False,  # thinking models burn the token budget reasoning; we want extraction only
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 400},
        "keep_alive": "15m",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
    }
    r = requests.post(OLLAMA_URL, json=body, timeout=300)
    if r.status_code == 400:  # older Ollama without the think parameter
        body.pop("think", None)
        r = requests.post(OLLAMA_URL, json=body, timeout=300)
    r.raise_for_status()
    msg = r.json().get("message", {})
    content = (msg.get("content") or "").strip()
    if not content:
        thinking = (msg.get("thinking") or "")[:400]
        return {"found": False, "value": None, "printed_label": None, "page": None,
                "source_string": None, "error": "empty content (thinking-mode ate the budget?)",
                "raw": thinking}
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        return {"found": False, "value": None, "printed_label": None, "page": None,
                "source_string": None, "error": f"json parse: {e}", "raw": content[:600]}




def ask_nuextract_native(model: str, q: dict, candidates: list) -> dict:
    """NuExtract v1.5 is not a chat model: '### Template / ### Text' in, raw JSON out."""
    import requests
    context = "\n\n".join(f"[PAGE {n}]\n{t}" for n, t in candidates)
    template = json.dumps({"value": "", "label": "", "page": "", "source": ""})
    prompt = (f"### Template:\n{template}\n"
              f"### Task:\nExtract '{q['metric']}' for segment '{q['segment']}' "
              f"for period '{q['period']}'. Leave all fields empty if not present.\n"
              f"### Text:\n{context}\n")
    body = {"model": model, "stream": False, "prompt": prompt,
            "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 300},
            "keep_alive": "15m"}
    r = requests.post("http://localhost:11434/api/generate", json=body, timeout=300)
    r.raise_for_status()
    raw = r.json().get("response", "").strip()

    inner = None
    start = raw.find("{")
    if start >= 0:  # balanced-brace scan for the first complete JSON object
        depth = 0
        for i, ch in enumerate(raw[start:], start):
            depth += ch == "{"
            depth -= ch == "}"
            if depth == 0:
                try:
                    inner = json.loads(raw[start:i + 1])
                except json.JSONDecodeError:
                    inner = None
                break
    if inner is None:  # lenient fallback: regex the fields out of malformed output
        inner = {k: m.group(1) for k in ("value", "label", "page", "source")
                 if (m := re.search(rf'"{k}"\s*:\s*"([^"]*)"', raw))}
        if not inner:
            return {"found": False, "value": None, "printed_label": None, "page": None,
                    "source_string": None, "error": "unparseable output", "raw": raw[:600]}
    val = str(inner.get("value") or "").strip() or None
    page = re.sub(r"[^0-9]", "", str(inner.get("page") or ""))
    return {"found": bool(val), "value": val,
            "printed_label": str(inner.get("label") or "").strip() or None,
            "page": int(page) if page else None,
            "source_string": str(inner.get("source") or "").strip() or None,
            "raw": raw[:600]}


# ---------- verify (Stage 5, verbatim level) ----------

def norm_ws(s: str) -> str:
    return " ".join(s.split())


def norm_val(v) -> str:
    if v is None:
        return ""
    m = re.search(r"[-+]?\d[\d,]*\.?\d*", str(v))  # numeric core: '₹229 crore' == '229', '$1,467' == '1,467'
    if m:
        return m.group(0).replace(",", "")
    return re.sub(r"[,\s₹$%]", "", str(v)).strip().lower()


def verify(answer: dict, pages: list) -> bool:
    """Does source_string appear verbatim (whitespace-normalized) on the cited page?"""
    if not answer.get("found") or not answer.get("source_string") or not answer.get("page"):
        return False
    pno = answer["page"]
    if not (1 <= pno <= len(pages)):
        return False
    return norm_ws(answer["source_string"]) in norm_ws(pages[pno - 1])


# ---------- scoring ----------

def score_one(q: dict, answer: dict, verified: bool) -> str:
    if answer.get("error") or answer.get("value") in (":{", ",", "{"):
        return "error"
    is_trap = q["expected"] is None
    found = bool(answer.get("found"))
    if is_trap:
        return "correct_null" if not found else "trap_taken"
    if not found:
        return "missed"
    got = norm_val(answer.get("value"))
    exp = norm_val(q["expected"]["value"])
    if got == exp:
        if not verified:
            return "correct_but_verify_fail"
        return "correct"
    if got in [norm_val(d) for d in q["distractors"].get("wrong_column", [])]:
        return "wrong_column"
    if got in [norm_val(d) for d in q["distractors"].get("wrong_segment", [])]:
        return "wrong_segment"
    return "wrong_other"


def report(results: list):
    from collections import Counter
    c = Counter(r["outcome"] for r in results)
    n = len(results)
    traps = [r for r in results if r["is_trap"]]
    real = [r for r in results if not r["is_trap"]]
    ok = sum(1 for r in real if r["outcome"] == "correct")
    print("\n" + "=" * 62)
    print("SPIKE 1 REPORT")
    print("=" * 62)
    print(f"questions: {n}  (extractable: {len(real)}, traps: {len(traps)})")
    print(f"\nHIT RATE (extractable, verified-correct): {ok}/{len(real)} = {ok/len(real):.0%}")
    print(f"TRAPS RESISTED: {sum(1 for r in traps if r['outcome']=='correct_null')}/{len(traps)}")
    print("\nbreakdown:")
    for k, v in sorted(c.items()):
        print(f"  {k:24s} {v}")
    print("\nper-question:")
    for r in results:
        flag = "OK " if r["outcome"] in ("correct", "correct_null") else ">> "
        print(f"  {flag}{r['id']:38s} {r['outcome']:22s} got={r.get('got')!s:12s} exp={r.get('exp')}")
    print("\nInterpretation guide:")
    print("  correct           value right, page cited, source string verified")
    print("  wrong_column      grabbed adjacent period column  <- most dangerous")
    print("  wrong_segment     grabbed same metric, other segment")
    print("  trap_taken        invented/borrowed a value for an unpublished metric")
    print("  missed            said not-found when the value was retrievable")
    print("  correct_but_verify_fail  right value but source_string not verbatim")


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs-dir", default="docs")
    ap.add_argument("--model", default="qwen3.5:9b")
    ap.add_argument("--nuextract-mode", action="store_true", help="use NuExtract v1.5 native template format")
    ap.add_argument("--dry-run", action="store_true", help="test parsing+retrieval only, no model")
    ap.add_argument("--score-only", help="re-score an existing results json")
    ap.add_argument("--ground-truth", default="ground_truth.json")
    args = ap.parse_args()

    gt = json.loads(Path(args.ground_truth).read_text())

    if args.score_only:
        results = json.loads(Path(args.score_only).read_text())
        report(results)
        return

    pages = load_pages(Path(args.docs_dir), gt)

    if args.dry_run:
        print("\n[dry-run] retrieval check: is the expected page inside the top-k candidates?")
        hits = 0
        evaluable = 0
        for q in gt["questions"]:
            cands = retrieve(pages[q["doc"]], q)
            cand_pages = [n for n, _ in cands]
            if q["expected"] is None:
                print(f"  TRAP {q['id']:38s} candidates={cand_pages}")
                continue
            evaluable += 1
            hit = any(p in cand_pages for p in q["expected"]["pages"])
            hits += hit
            print(f"  {'OK ' if hit else '>> '}{q['id']:38s} expected p{q['expected']['pages']}  candidates={cand_pages}")
        print(f"\nretrieval hit rate: {hits}/{evaluable}")
        return

    results = []
    for q in gt["questions"]:
        cands = retrieve(pages[q["doc"]], q)
        t0 = time.time()
        try:
            answer = (ask_nuextract_native if args.nuextract_mode else ask_model)(args.model, q, cands)
        except Exception as e:
            answer = {"found": False, "value": None, "printed_label": None,
                      "page": None, "source_string": None, "error": str(e)}
        verified = verify(answer, pages[q["doc"]])
        outcome = score_one(q, answer, verified)
        results.append({
            "id": q["id"], "is_trap": q["expected"] is None, "outcome": outcome,
            "got": answer.get("value"), "exp": (q["expected"] or {}).get("value"),
            "answer": answer, "verified": verified,
            "candidates": [n for n, _ in cands], "secs": round(time.time() - t0, 1),
        })
        print(f"[{results[-1]['secs']:>5}s] {q['id']:38s} -> {outcome}")

    out = Path("results.json")
    out.write_text(json.dumps(results, indent=2))
    print(f"\nsaved {out}")
    report(results)


if __name__ == "__main__":
    main()
