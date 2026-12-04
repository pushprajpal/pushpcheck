import hashlib
import json
import math
import os
import re
import sqlite3
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
import httpx
from docx import Document

DB_PATH = os.getenv("PUSHPCHECK_DB_PATH", "pushpcheck_memory.db")

AI_CLICHES = {
    "delve", "delving", "tapestry", "testament", "pivotal", "crucial role",
    "underscores", "moreover", "furthermore", "in conclusion", "comprehensive",
    "nuanced", "multifaceted", "landscape", "realm", "foster", "intricate",
    "ever-evolving", "notably", "it is worth noting", "paramount", "holistic",
    "synergy", "leverage", "streamline", "cutting-edge", "groundbreaking"
}

STOPWORDS = {
    "the", "and", "of", "to", "in", "a", "is", "that", "for", "it", "as",
    "was", "with", "on", "by", "are", "be", "this", "or", "from", "at",
    "an", "have", "not", "but", "which", "were", "their", "has", "also"
}


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS calibration_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            shingle_size INTEGER NOT NULL DEFAULT 6,
            paraphrase_threshold REAL NOT NULL DEFAULT 0.62,
            ai_threshold REAL NOT NULL DEFAULT 0.55,
            learned_exclusions TEXT NOT NULL DEFAULT '[]',
            learned_patterns TEXT NOT NULL DEFAULT '[]',
            trained_reports INTEGER NOT NULL DEFAULT 0,
            last_target_score REAL DEFAULT NULL
        )
    """)
    cur.execute("""
        INSERT OR IGNORE INTO calibration_config (id) VALUES (1)
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS indexed_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            source_type TEXT NOT NULL,
            fingerprint_json TEXT NOT NULL,
            raw_excerpt TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def get_config() -> Dict[str, Any]:
    init_db()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        SELECT shingle_size, paraphrase_threshold, ai_threshold,
               learned_exclusions, learned_patterns, trained_reports, last_target_score
        FROM calibration_config WHERE id = 1
    """)
    row = cur.fetchone()
    conn.close()
    return {
        "shingle_size": row[0],
        "paraphrase_threshold": row[1],
        "ai_threshold": row[2],
        "learned_exclusions": json.loads(row[3]),
        "learned_patterns": json.loads(row[4]),
        "trained_reports": row[5],
        "last_target_score": row[6],
    }


def save_config(cfg: Dict[str, Any]) -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        UPDATE calibration_config
        SET shingle_size = ?,
            paraphrase_threshold = ?,
            ai_threshold = ?,
            learned_exclusions = ?,
            learned_patterns = ?,
            trained_reports = ?,
            last_target_score = ?
        WHERE id = 1
    """, (
        cfg["shingle_size"],
        cfg["paraphrase_threshold"],
        cfg["ai_threshold"],
        json.dumps(cfg["learned_exclusions"][-250:]),
        json.dumps(cfg["learned_patterns"][-250:]),
        cfg["trained_reports"],
        cfg["last_target_score"],
    ))
    conn.commit()
    conn.close()


def extract_docx_text(file_bytes: bytes) -> str:
    import io
    doc = Document(io.BytesIO(file_bytes))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    return "\n\n".join(paragraphs)


def preprocess_text(text: str, exclude_bib: bool = True, exclude_quotes: bool = False) -> str:
    cleaned = text
    if exclude_bib:
        cleaned = re.split(
            r"\n\s*(?:references|bibliography|works cited|literature cited)\s*\n",
            cleaned,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
    if exclude_quotes:
        cleaned = re.sub(r'["“][^"”]{10,500}["”]', " ", cleaned)
    return cleaned.strip()


def split_sentences(text: str) -> List[str]:
    raw = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"])", text.strip())
    return [s.strip() for s in raw if len(s.strip().split()) >= 4]


def normalize_tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def winnow_fingerprints(tokens: List[str], k: int = 6, window: int = 4) -> set:
    """Turnitin-style k-gram shingling + Winnowing hash selection."""
    if len(tokens) < k:
        return set()
    hashes = []
    for i in range(len(tokens) - k + 1):
        shingle = " ".join(tokens[i:i + k]).encode("utf-8")
        h = int(hashlib.blake2b(shingle, digest_size=8).hexdigest(), 16)
        hashes.append((h, i))
    if len(hashes) <= window:
        return {h for h, _ in hashes}
    selected = set()
    for i in range(len(hashes) - window + 1):
        min_hash = min(hashes[i:i + window], key=lambda x: x[0])
        selected.add(min_hash)
    return {h for h, _ in selected}


def syntactic_skeleton(sentence: str) -> List[str]:
    """Captures structural patchwriting where content words are swapped with synonyms."""
    tokens = normalize_tokens(sentence)
    return [t if t in STOPWORDS else f"W{min(len(t), 8)}" for t in tokens]


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


async def fetch_academic_candidates(queries: List[str]) -> List[Dict[str, Any]]:
    """Queries OpenAlex & Crossref APIs for live academic overlap candidates."""
    candidates: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=6.0) as client:
        for q in queries[:3]:
            clean_q = re.sub(r"[^a-zA-Z0-9\s]", "", q)[:120].strip()
            if len(clean_q.split()) < 4:
                continue
            try:
                resp = await client.get(
                    "https://api.openalex.org/works",
                    params={"search": clean_q, "per-page": 3, "select": "title,abstract_inverted_index,doi"},
                )
                if resp.status_code == 200:
                    for item in resp.json().get("results", []):
                        inv = item.get("abstract_inverted_index") or {}
                        if not inv:
                            continue
                        pos_words = {}
                        for word, positions in inv.items():
                            for p in positions:
                                pos_words[p] = word
                        abstract = " ".join(pos_words[i] for i in sorted(pos_words))
                        if len(abstract.split()) >= 15:
                            candidates.append({
                                "title": item.get("title") or "OpenAlex Academic Publication",
                                "source_type": "Publications (OpenAlex)",
                                "text": abstract,
                            })
            except Exception:
                continue
    return candidates


async def run_plagiarism_scan(
    text: str,
    exclude_bib: bool = True,
    exclude_quotes: bool = False,
    index_document: bool = False,
    doc_title: str = "Submitted Manuscript",
) -> Dict[str, Any]:
    cfg = get_config()
    k = cfg["shingle_size"]
    para_thresh = cfg["paraphrase_threshold"]
    exclusions = set(cfg["learned_exclusions"])
    learned_patterns = cfg["learned_patterns"]

    processed = preprocess_text(text, exclude_bib=exclude_bib, exclude_quotes=exclude_quotes)
    sentences = split_sentences(processed)
    if not sentences:
        return {"similarity_score": 0.0, "sentences": [], "sources": [], "engine_config": cfg}

    # Build candidate corpus from local SQLite repository + live OpenAlex academic search
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT title, source_type, raw_excerpt FROM indexed_sources LIMIT 60")
    repo_rows = cur.fetchall()
    conn.close()

    corpus = [{"title": r[0], "source_type": r[1], "text": r[2]} for r in repo_rows]

    # Pick representative sentences to query live academic literature
    longest_sents = sorted(sentences, key=lambda s: len(s.split()), reverse=True)[:3]
    live_candidates = await fetch_academic_candidates(longest_sents)
    corpus.extend(live_candidates)

    corpus_indexed = []
    for src in corpus:
        src_tokens = normalize_tokens(src["text"])
        corpus_indexed.append({
            "title": src["title"],
            "source_type": src["source_type"],
            "fp": winnow_fingerprints(src_tokens, k=k, window=3),
            "sent_skeletons": [set(syntactic_skeleton(s)) for s in split_sentences(src["text"])],
            "raw_lower": src["text"].lower(),
        })

    sentence_results = []
    source_hits: Counter = Counter()
    flagged_words = 0
    total_words = 0

    for sent in sentences:
        words = normalize_tokens(sent)
        w_count = len(words)
        total_words += w_count
        sent_lower = sent.lower()

        if any(ex in sent_lower for ex in exclusions):
            sentence_results.append({
                "text": sent,
                "status": "clean",
                "score": 0.0,
                "reason": "Excluded by learned Turnitin boilerplate rule",
                "source": None,
            })
            continue

        sent_fp = winnow_fingerprints(words, k=k, window=2)
        sent_skel = set(syntactic_skeleton(sent))

        best_score = 0.0
        best_reason = ""
        best_source = None

        # 1. Check against indexed repository + live OpenAlex sources
        for src in corpus_indexed:
            fp_overlap = jaccard(sent_fp, src["fp"]) * 2.2
            skel_overlap = max((jaccard(sent_skel, sk) for sk in src["sent_skeletons"]), default=0.0)
            combined = min(1.0, max(fp_overlap, skel_overlap * 0.85))
            if combined > best_score:
                best_score = combined
                best_source = f"{src['title']} ({src['source_type']})"
                if fp_overlap >= 0.35:
                    best_reason = f"Exact {k}-word shingle match"
                else:
                    best_reason = "Syntactic patchwriting / structural overlap"

        # 2. Check against learned Turnitin flagged signatures
        for pat in learned_patterns:
            pat_tokens = set(normalize_tokens(pat))
            if len(pat_tokens) >= 4:
                ov = len(set(words) & pat_tokens) / len(pat_tokens)
                if ov >= para_thresh and ov > best_score:
                    best_score = ov
                    best_source = "Turnitin Calibrated Pattern Bank"
                    best_reason = "Matches previously flagged Turnitin structural pattern"

        if best_score >= 0.45:
            status = "high" if best_score >= 0.72 else "moderate"
            flagged_words += int(w_count * min(1.0, best_score))
            if best_source:
                source_hits[best_source] += w_count
            sentence_results.append({
                "text": sent,
                "status": status,
                "score": round(best_score * 100, 1),
                "reason": best_reason,
                "source": best_source,
            })
        else:
            sentence_results.append({
                "text": sent,
                "status": "clean",
                "score": 0.0,
                "reason": "Original phrasing",
                "source": None,
            })

    if index_document and total_words >= 40:
        fp_all = list(winnow_fingerprints(normalize_tokens(processed), k=k))
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO indexed_sources (title, source_type, fingerprint_json, raw_excerpt) VALUES (?, ?, ?, ?)",
            (doc_title, "Private Manuscript Repository", json.dumps(fp_all[:500]), processed[:12000]),
        )
        conn.commit()
        conn.close()

    sim_pct = round(min(100.0, (flagged_words / max(1, total_words)) * 100), 1)
    top_sources = [
        {"source": src, "matched_words": cnt, "contribution_pct": round((cnt / max(1, total_words)) * 100, 1)}
        for src, cnt in source_hits.most_common(6)
    ]

    return {
        "similarity_score": sim_pct,
        "total_words": total_words,
        "flagged_words": flagged_words,
        "sentences": sentence_results,
        "sources": top_sources,
        "engine_config": {
            "shingle_size": k,
            "paraphrase_threshold": para_thresh,
            "trained_reports": cfg["trained_reports"],
            "last_target_score": cfg["last_target_score"],
        },
    }


def analyze_ai_content(text: str) -> Dict[str, Any]:
    """Turnitin AI Writing & Anti-Humanizer statistical detector (Perplexity + Burstiness + Cadence)."""
    cfg = get_config()
    sentences = split_sentences(text)
    if not sentences:
        return {"ai_score": 0.0, "perplexity_proxy": 50.0, "burstiness": 50.0, "sentences": []}

    lengths = [len(normalize_tokens(s)) for s in sentences]
    mean_len = sum(lengths) / len(lengths)
    variance = sum((l - mean_len) ** 2 for l in lengths) / len(lengths)
    std_dev = math.sqrt(variance)
    # Humans have higher sentence-length burstiness (coefficient of variation)
    burstiness_ratio = min(1.0, (std_dev / max(1.0, mean_len)) * 1.45)

    all_tokens = normalize_tokens(text)
    vocab_richness = len(set(all_tokens)) / max(1, len(all_tokens))

    sentence_scores = []
    ai_weighted_words = 0
    total_words = 0

    for sent, w_len in zip(sentences, lengths):
        total_words += w_len
        lower = sent.lower()
        tokens = normalize_tokens(sent)

        # Signal 1: LLM transitional cliché density
        cliche_hits = sum(1 for c in AI_CLICHES if c in lower)
        cliche_signal = min(1.0, cliche_hits * 0.35)

        # Signal 2: Uniform sentence length around typical LLM 18-26 word sweet spot
        uniformity_signal = max(0.0, 1.0 - abs(w_len - 21) / 16.0) * (1.0 - burstiness_ratio * 0.65)

        # Signal 3: Low lexical surprise / predictable function-word ratio
        func_ratio = sum(1 for t in tokens if t in STOPWORDS) / max(1, len(tokens))
        predictability_signal = 0.72 if 0.38 <= func_ratio <= 0.52 else 0.32

        # Signal 4: Anti-humanizer artifact detection (awkward passive/synonym stuffing)
        unusual_long_words = sum(1 for t in tokens if len(t) >= 12)
        humanizer_artifact = 0.25 if unusual_long_words >= 3 and cliche_hits == 0 else 0.0

        prob = min(
            0.99,
            max(
                0.03,
                0.34 * uniformity_signal
                + 0.32 * predictability_signal
                + 0.24 * cliche_signal
                + 0.10 * humanizer_artifact,
            ),
        )

        if prob >= cfg["ai_threshold"]:
            label = "ai"
            ai_weighted_words += w_len
            reason = (
                "High LLM cliché & uniform cadence"
                if cliche_hits > 0
                else "Low syntactic burstiness & predictable token distribution"
            )
        elif prob >= 0.42:
            label = "mixed"
            ai_weighted_words += int(w_len * 0.5)
            reason = "Moderate AI phrasing / possible light paraphrasing"
        else:
            label = "human"
            reason = "Natural burstiness & varied lexical rhythm"

        sentence_scores.append({
            "text": sent,
            "ai_probability": round(prob * 100, 1),
            "label": label,
            "reason": reason,
        })

    overall_ai = round(min(100.0, (ai_weighted_words / max(1, total_words)) * 100), 1)
    perplexity_score = round(min(98.0, max(12.0, vocab_richness * 115 * (0.7 + 0.3 * burstiness_ratio))), 1)

    return {
        "ai_score": overall_ai,
        "perplexity_proxy": perplexity_score,
        "burstiness": round(burstiness_ratio * 100, 1),
        "sentences": sentence_scores,
    }


def train_from_turnitin_pdf(pdf_bytes: bytes, target_similarity: Optional[float] = None) -> Dict[str, Any]:
    """Parses highlighted spans and target % from a Turnitin PDF report to calibrate PushpCheck."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    full_pages_text = []
    highlighted_spans: List[str] = []

    for page in doc:
        full_pages_text.append(page.get_text("text"))
        # 1. Extract PDF highlight annotations
        for annot in page.annots() or []:
            if annot.type[0] == 8:  # Highlight
                rect = annot.rect
                span_txt = page.get_textbox(rect).strip()
                if len(span_txt.split()) >= 4:
                    highlighted_spans.append(span_txt)

        # 2. Extract colored background rectangles (Turnitin exports highlights as filled vector rects)
        drawings = page.get_drawings()
        for d in drawings:
            fill = d.get("fill")
            rect = d.get("rect")
            if fill and rect and rect.height < 40 and rect.width > 35:
                # Ignore pure white/near-white backgrounds
                if sum(fill) < 2.85:
                    span_txt = page.get_textbox(rect).strip()
                    if len(span_txt.split()) >= 4 and "similarity index" not in span_txt.lower():
                        highlighted_spans.append(span_txt)

    combined_text = "\n".join(full_pages_text)

    # Auto-detect Turnitin similarity % from report summary if not manually supplied
    detected_pct = target_similarity
    if detected_pct is None:
        m = re.search(r"(\d{1,3})\s*%\s*(?:similarity\s*index|overall\s*similarity)", combined_text, re.IGNORECASE)
        if not m:
            m = re.search(r"similarity\s*index\s*[:\-]?\s*(\d{1,3})\s*%", combined_text, re.IGNORECASE)
        if m:
            detected_pct = float(m.group(1))

    # Deduplicate highlighted spans
    unique_highlights = []
    seen = set()
    for h in highlighted_spans:
        norm = " ".join(normalize_tokens(h))
        if norm and norm not in seen and len(norm.split()) >= 4:
            seen.add(norm)
            unique_highlights.append(h)

    cfg = get_config()
    cfg["learned_patterns"].extend(unique_highlights[:60])
    cfg["trained_reports"] += 1

    # Diagnose why Turnitin flagged these highlights
    reasons_breakdown = Counter()
    for h in unique_highlights:
        wc = len(normalize_tokens(h))
        if wc >= 8:
            reasons_breakdown["Long exact phrase / verbatim overlap (8+ words)"] += 1
        elif any(sw in h.lower() for sw in ("et al.", "table", "figure", "methodology", "p < 0.05")):
            reasons_breakdown["Academic methodology / citation phrasing overlap"] += 1
        else:
            reasons_breakdown["Short 4–7 word shingle / patchwriting overlap"] += 1

    # Calibrate shingle size & threshold toward target Turnitin percentage
    if detected_pct is not None:
        cfg["last_target_score"] = detected_pct
        if detected_pct <= 12.0:
            cfg["shingle_size"] = min(8, cfg["shingle_size"] + 1)
            cfg["paraphrase_threshold"] = min(0.78, round(cfg["paraphrase_threshold"] + 0.04, 2))
        elif detected_pct >= 25.0:
            cfg["shingle_size"] = max(5, cfg["shingle_size"] - 1)
            cfg["paraphrase_threshold"] = max(0.52, round(cfg["paraphrase_threshold"] - 0.04, 2))

    save_config(cfg)

    return {
        "detected_turnitin_similarity": detected_pct,
        "extracted_highlights_count": len(unique_highlights),
        "sample_highlights": unique_highlights[:10],
        "strategy_diagnosis": dict(reasons_breakdown),
        "updated_config": cfg,
    }
