import hashlib
import io
import json
import math
import os
import re
import sqlite3
from collections import Counter
from typing import Any, Dict, List, Optional

import fitz  # PyMuPDF
import httpx
from docx import Document
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

DB_PATH = os.getenv("PUSHPCHECK_DB_PATH", "pushpcheck_v3.db")

app = FastAPI(title="PushpCheck • Citeloom AI & Turnitin Suite", version="3.2.0")
from modules.paraphraser import router as paraphraser_router
app.include_router(paraphraser_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

AI_CLICHES = {
    "delve", "delving", "tapestry", "testament", "pivotal", "crucial role",
    "underscores", "moreover", "furthermore", "in conclusion", "comprehensive",
    "nuanced", "multifaceted", "landscape", "realm", "foster", "intricate",
    "ever-evolving", "notably", "it is worth noting", "paramount", "holistic",
    "synergy", "leverage", "streamline", "cutting-edge", "groundbreaking",
    "plays a vital role", "it is important to note", "shed light on",
    "despite these risks", "ironically", "additionally"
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
        CREATE TABLE IF NOT EXISTS calibration (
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
    cur.execute("INSERT OR IGNORE INTO calibration (id) VALUES (1)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS repo_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            source_type TEXT NOT NULL,
            raw_excerpt TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


init_db()


def get_config() -> Dict[str, Any]:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        SELECT shingle_size, paraphrase_threshold, ai_threshold,
               learned_exclusions, learned_patterns, trained_reports, last_target_score
        FROM calibration WHERE id = 1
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
        UPDATE calibration
        SET shingle_size = ?, paraphrase_threshold = ?, ai_threshold = ?,
            learned_exclusions = ?, learned_patterns = ?, trained_reports = ?, last_target_score = ?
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


def normalize_tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def split_sentences(text: str) -> List[str]:
    raw = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(\[])", text.strip())
    return [s.strip() for s in raw if len(s.strip().split()) >= 4]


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


def winnow_fingerprints(tokens: List[str], k: int = 6, window: int = 4) -> set:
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
        selected.add(min(hashes[i:i + window], key=lambda x: x[0]))
    return {h for h, _ in selected}


def syntactic_skeleton(sentence: str) -> List[str]:
    tokens = normalize_tokens(sentence)
    return [t if t in STOPWORDS else f"W{min(len(t), 8)}" for t in tokens]


def jaccard(a: set, b: set) -> float:
    return (len(a & b) / len(a | b)) if (a and b) else 0.0


async def fetch_openalex_sources(queries: List[str]) -> List[Dict[str, str]]:
    candidates: List[Dict[str, str]] = []
    async with httpx.AsyncClient(timeout=5.0) as client:
        for q in queries[:3]:
            clean_q = re.sub(r"[^a-zA-Z0-9\s]", "", q)[:120].strip()
            if len(clean_q.split()) < 4:
                continue
            try:
                resp = await client.get(
                    "https://api.openalex.org/works",
                    params={"search": clean_q, "per-page": 3, "select": "title,abstract_inverted_index"},
                )
                if resp.status_code == 200:
                    for item in resp.json().get("results", []):
                        inv = item.get("abstract_inverted_index") or {}
                        if not inv:
                            continue
                        pos_words = {p: w for w, positions in inv.items() for p in positions}
                        abstract = " ".join(pos_words[i] for i in sorted(pos_words))
                        if len(abstract.split()) >= 15:
                            candidates.append({
                                "title": item.get("title") or "OpenAlex Publication",
                                "source_type": "Academic Publication",
                                "text": abstract,
                            })
            except Exception:
                continue
    return candidates


class ScanRequest(BaseModel):
    text: str
    exclude_bibliography: bool = True
    exclude_quotes: bool = False
    index_in_repository: bool = False
    title: str = "Submitted Manuscript"


class RewriteRequest(BaseModel):
    text: str
    mode: str = "Academic"


class ExportDocxRequest(BaseModel):
    text: str
    filename: str = "PushpCheck_Manuscript.docx"


@app.post("/api/extract-docx")
async def api_extract_docx(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Please upload a valid .docx file.")
    data = await file.read()
    doc = Document(io.BytesIO(data))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    text = "\n\n".join(paragraphs)
    return {"filename": file.filename, "text": text, "word_count": len(text.split())}


@app.post("/api/export-docx")
async def api_export_docx(req: ExportDocxRequest):
    doc = Document()
    for para in req.text.split("\n\n"):
        if para.strip():
            doc.add_paragraph(para.strip())
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{req.filename}"'},
    )


@app.post("/api/plagiarism")
async def api_plagiarism(req: ScanRequest):
    if len(req.text.strip().split()) < 10:
        raise HTTPException(status_code=400, detail="Enter at least 10 words to scan.")

    cfg = get_config()
    k = cfg["shingle_size"]
    para_thresh = cfg["paraphrase_threshold"]
    exclusions = set(cfg["learned_exclusions"])
    learned_patterns = cfg["learned_patterns"]

    processed = preprocess_text(req.text, exclude_bib=req.exclude_bibliography, exclude_quotes=req.exclude_quotes)
    sentences = split_sentences(processed)
    if not sentences:
        return {"similarity_score": 0.0, "total_words": 0, "flagged_words": 0, "sentences": [], "sources": [], "engine_config": cfg}

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT title, source_type, raw_excerpt FROM repo_sources LIMIT 60")
    corpus = [{"title": r[0], "source_type": r[1], "text": r[2]} for r in cur.fetchall()]
    conn.close()

    longest_sents = sorted(sentences, key=lambda s: len(s.split()), reverse=True)[:3]
    corpus.extend(await fetch_openalex_sources(longest_sents))

    corpus_indexed = [
        {
            "title": src["title"],
            "source_type": src["source_type"],
            "fp": winnow_fingerprints(normalize_tokens(src["text"]), k=k, window=3),
            "sent_skeletons": [set(syntactic_skeleton(s)) for s in split_sentences(src["text"])],
        }
        for src in corpus
    ]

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
            sentence_results.append({"text": sent, "status": "clean", "score": 0.0, "reason": "Turnitin exclusion rule", "source": None})
            continue

        sent_fp = winnow_fingerprints(words, k=k, window=2)
        sent_skel = set(syntactic_skeleton(sent))
        best_score, best_reason, best_source = 0.0, "", None

        for src in corpus_indexed:
            fp_ov = jaccard(sent_fp, src["fp"]) * 2.2
            skel_ov = max((jaccard(sent_skel, sk) for sk in src["sent_skeletons"]), default=0.0)
            combined = min(1.0, max(fp_ov, skel_ov * 0.85))
            if combined > best_score:
                best_score = combined
                best_source = f"{src['title']} ({src['source_type']})"
                best_reason = f"Exact {k}-gram Winnowing match" if fp_ov >= 0.35 else "Syntactic patchwriting overlap"

        for pat in learned_patterns:
            pat_tokens = set(normalize_tokens(pat))
            if len(pat_tokens) >= 4:
                ov = len(set(words) & pat_tokens) / len(pat_tokens)
                if ov >= para_thresh and ov > best_score:
                    best_score = ov
                    best_source = "Turnitin Calibrated Pattern Bank"
                    best_reason = "Matches Turnitin-flagged phrase structure"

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
            sentence_results.append({"text": sent, "status": "clean", "score": 0.0, "reason": "Original phrasing", "source": None})

    if req.index_in_repository and total_words >= 40:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO repo_sources (title, source_type, raw_excerpt) VALUES (?, ?, ?)",
            (req.title, "Private Manuscript Repo", processed[:12000]),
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
        "engine_config": cfg,
    }


def analyze_ai_sliding_window(text: str) -> Dict[str, Any]:
    """Sliding-window burstiness & Shannon entropy AI detector."""
    cfg = get_config()
    sentences = split_sentences(text)
    if not sentences:
        return {"ai_score": 0.0, "burstiness": 50.0, "entropy_index": 50.0, "sentences": []}

    lengths = [len(normalize_tokens(s)) for s in sentences]
    mean_len = sum(lengths) / len(lengths)
    std_dev = math.sqrt(sum((l - mean_len) ** 2 for l in lengths) / len(lengths))
    burstiness_ratio = min(1.0, (std_dev / max(1.0, mean_len)) * 1.45)

    all_tokens = normalize_tokens(text)
    freq = Counter(all_tokens)
    total_tok = max(1, len(all_tokens))
    shannon_entropy = -sum((c / total_tok) * math.log2(c / total_tok) for c in freq.values())
    normalized_entropy = min(100.0, max(10.0, (shannon_entropy / 10.5) * 100))

    sentence_scores = []
    ai_weighted_words = 0
    total_words = 0

    for idx, (sent, w_len) in enumerate(zip(sentences, lengths)):
        total_words += w_len
        lower = sent.lower()
        tokens = normalize_tokens(sent)

        win_slice = lengths[max(0, idx - 1):min(len(lengths), idx + 2)]
        win_mean = sum(win_slice) / len(win_slice)
        win_std = math.sqrt(sum((x - win_mean) ** 2 for x in win_slice) / len(win_slice))
        local_burstiness = min(1.0, (win_std / max(1.0, win_mean)) * 1.4)

        cliche_hits = sum(1 for c in AI_CLICHES if c in lower)
        cliche_sig = min(1.0, cliche_hits * 0.36)
        uniformity_sig = max(0.0, 1.0 - abs(w_len - 21) / 16.0) * (1.0 - local_burstiness * 0.65)
        func_ratio = sum(1 for t in tokens if t in STOPWORDS) / max(1, len(tokens))
        predictability_sig = 0.74 if 0.38 <= func_ratio <= 0.52 else 0.30

        prob = min(0.99, max(0.03, 0.36 * uniformity_sig + 0.34 * predictability_sig + 0.30 * cliche_sig))

        if prob >= cfg["ai_threshold"]:
            label = "ai"
            ai_weighted_words += w_len
            reason = "LLM transitional cliché & low window burstiness" if cliche_hits else "Uniform sliding-window cadence & low entropy"
        elif prob >= 0.42:
            label = "mixed"
            ai_weighted_words += int(w_len * 0.5)
            reason = "Moderate LLM syntactic regularity"
        else:
            label = "human"
            reason = "High burstiness & natural lexical entropy"

        sentence_scores.append({
            "text": sent,
            "ai_probability": round(prob * 100, 1),
            "label": label,
            "reason": reason,
        })

    overall_ai = round(min(100.0, (ai_weighted_words / max(1, total_words)) * 100), 1)
    return {
        "ai_score": overall_ai,
        "burstiness": round(burstiness_ratio * 100, 1),
        "entropy_index": round(normalized_entropy, 1),
        "sentences": sentence_scores,
    }


@app.post("/api/ai-detect")
async def api_ai_detect(req: ScanRequest):
    if len(req.text.strip().split()) < 10:
        raise HTTPException(status_code=400, detail="Enter at least 10 words for AI detection.")
    return analyze_ai_sliding_window(req.text)


def build_rewrite_prompt(text: str, mode: str) -> str:
    if mode == "Humanize":
        return (
            "Rewrite the following academic/technical text so it reads like authentic human scholarship "
            "while preserving 100% of its factual claims, numbers, units, and in-text citations (e.g., [1], (Smith, 2024)).\n"
            "STRICT PATTERN-BREAKING RULES:\n"
            "1. Break uniform sentence cadence: mix short, direct sentences (6–11 words) with longer detailed ones (24–32 words).\n"
            "2. Do NOT use trailing participial -ing clauses (avoid ', flagging...', ', enabling...', ', triggering...', ', allowing...'). Start a new short sentence instead.\n"
            "3. Remove all AI clichés: delve, tapestry, pivotal, moreover, furthermore, additionally, underscores, comprehensive, despite these risks, ironically.\n"
            "4. Never preserve the original sentence order if restructuring makes it read more naturally.\n"
            "5. Ensure every sentence is grammatically complete with zero typos.\n"
            "Return ONLY the rewritten text.\n\n"
            f"TEXT:\n{text}"
        )
    return (
        f"Paraphrase the following text in '{mode}' style. Keep all citations, data, numbers, and technical terms intact "
        "while restructuring clause order to eliminate verbatim n-gram overlap. Return ONLY the paraphrased text.\n\n"
        f"TEXT:\n{text}"
    )


def rule_based_fallback(text: str, mode: str) -> str:
    replacements = {
        "delve into": "examine",
        "delving into": "examining",
        "plays a crucial role": "matters directly",
        "crucial role": "central part",
        "furthermore,": "beyond this,",
        "moreover,": "in addition,",
        "in conclusion,": "taken together,",
        "underscores": "highlights",
        "comprehensive": "detailed",
        "multifaceted": "complex",
        "tapestry": "network",
        "pivotal": "key",
        "utilize": "use",
        "facilitate": "support",
        "subsequently": "later",
    }
    out = text
    for k, v in replacements.items():
        out = re.sub(rf"\b{re.escape(k)}\b", v, out, flags=re.IGNORECASE)
    if mode == "Shorten":
        sents = re.split(r"(?<=[.!?])\s+", out)
        out = " ".join(s for i, s in enumerate(sents) if i % 3 != 2 or len(sents) <= 2)
    return out


async def cloud_free_tier_rewrite(text: str, mode: str) -> tuple[str, str]:
    """Tries Google Gemini Free Tier first, then fails over automatically to Groq Free Tier."""
    prompt = build_rewrite_prompt(text, mode)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    temp = 0.85 if mode == "Humanize" else 0.65

    async with httpx.AsyncClient(timeout=30.0) as client:
        # 1. Primary: Google Gemini Free Tier
        if gemini_key:
            for g_model in ("gemini-2.5-flash", "gemini-2.0-flash"):
                try:
                    resp = await client.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent",
                        params={"key": gemini_key},
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"temperature": temp, "topP": 0.92},
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        cand = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                        if cand:
                            return cand, f"Google Gemini ({g_model})"
                except Exception:
                    continue

        # 2. Automatic Failover: Groq Free Tier
        if groq_key:
            for groq_model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
                try:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                        json={
                            "model": groq_model,
                            "messages": [{"role": "user", "content": prompt}],
                            "temperature": temp,
                            "top_p": 0.92,
                        },
                    )
                    if resp.status_code == 200:
                        cand = resp.json()["choices"][0]["message"]["content"].strip()
                        if cand:
                            return cand, f"GroqCloud ({groq_model})"
                except Exception:
                    continue

    return rule_based_fallback(text, mode), "Local Rule Engine (Add GEMINI_API_KEY or GROQ_API_KEY)"


@app.post("/api/rewrite")
async def api_rewrite(req: RewriteRequest):
    if len(req.text.strip().split()) < 5:
        raise HTTPException(status_code=400, detail="Enter text to rewrite.")
    before_ai = analyze_ai_sliding_window(req.text)
    rewritten, provider = await cloud_free_tier_rewrite(req.text, req.mode)
    after_ai = analyze_ai_sliding_window(rewritten)

    # Automatic second cadence pass if Humanize AI score stays >= 35%
    if req.mode == "Humanize" and after_ai["ai_score"] >= 35.0 and (os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY")):
        rewritten, provider = await cloud_free_tier_rewrite(rewritten, "Humanize")
        after_ai = analyze_ai_sliding_window(rewritten)

    return {
        "mode": req.mode,
        "provider": provider,
        "rewritten_text": rewritten,
        "before_ai_score": before_ai["ai_score"],
        "after_ai_score": after_ai["ai_score"],
        "after_burstiness": after_ai["burstiness"],
    }


@app.post("/api/train-turnitin")
async def api_train_turnitin(
    file: UploadFile = File(...),
    target_similarity: Optional[float] = Form(None),
):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a Turnitin similarity report (.pdf).")
    pdf_bytes = await file.read()
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    full_pages = []
    highlighted_spans: List[str] = []

    for page in doc:
        full_pages.append(page.get_text("text"))
        for annot in page.annots() or []:
            if annot.type[0] == 8:
                span_txt = page.get_textbox(annot.rect).strip()
                if len(span_txt.split()) >= 4:
                    highlighted_spans.append(span_txt)
        for d in page.get_drawings():
            fill = d.get("fill")
            rect = d.get("rect")
            if fill and rect and rect.height < 40 and rect.width > 35 and sum(fill) < 2.85:
                span_txt = page.get_textbox(rect).strip()
                if len(span_txt.split()) >= 4 and "similarity index" not in span_txt.lower():
                    highlighted_spans.append(span_txt)

    doc.close()
    combined = "\n".join(full_pages)
    detected_pct = target_similarity
    if detected_pct is None:
        m = re.search(r"(\d{1,3})\s*%\s*(?:similarity\s*index|overall\s*similarity)", combined, re.IGNORECASE)
        if not m:
            m = re.search(r"similarity\s*index\s*[:\-]?\s*(\d{1,3})\s*%", combined, re.IGNORECASE)
        if m:
            detected_pct = float(m.group(1))

    unique_hl, seen = [], set()
    for h in highlighted_spans:
        norm = " ".join(normalize_tokens(h))
        if norm and norm not in seen and len(norm.split()) >= 4:
            seen.add(norm)
            unique_hl.append(h)

    cfg = get_config()
    cfg["learned_patterns"].extend(unique_hl[:60])
    cfg["trained_reports"] += 1

    reasons = Counter()
    for h in unique_hl:
        wc = len(normalize_tokens(h))
        if wc >= 8:
            reasons["Verbatim 8+ word phrase overlap"] += 1
        elif any(sw in h.lower() for sw in ("et al.", "table", "figure", "methodology")):
            reasons["Academic methodology / citation phrasing"] += 1
        else:
            reasons["Short 4–7 word shingle / patchwriting"] += 1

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
        "extracted_highlights_count": len(unique_hl),
        "strategy_diagnosis": dict(reasons),
        "updated_config": cfg,
    }


@app.get("/api/config")
async def api_config():
    cfg = get_config()
    cfg["gemini_ready"] = bool(os.getenv("GEMINI_API_KEY"))
    cfg["groq_ready"] = bool(os.getenv("GROQ_API_KEY"))
    return cfg


@app.get("/health")
async def health():
    return {"status": "ok", "version": "3.2.0"}


UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>PushpCheck • Citeloom AI & Turnitin Diagnostics Suite</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    body { font-family: 'Inter', system-ui, -apple-system, sans-serif; background: #f4f6f9; }
    .nav-btn.active { background: #e8f5ee; color: #15803d; font-weight: 600; border-right: 3px solid #16a34a; }
    .hl-high { background: #fee2e2; border-bottom: 2px solid #dc2626; padding: 1px 3px; border-radius: 3px; }
    .hl-moderate { background: #fef3c7; border-bottom: 2px solid #d97706; padding: 1px 3px; border-radius: 3px; }
    .hl-ai { background: #ffedd5; border-bottom: 2px solid #ea580c; padding: 1px 3px; border-radius: 3px; }
    .hl-mixed { background: #fef9c3; border-bottom: 2px solid #ca8a04; padding: 1px 3px; border-radius: 3px; }
  </style>
</head>
<body class="h-screen flex flex-col overflow-hidden text-slate-800">

  <header class="h-14 bg-white border-b border-slate-200 px-5 flex items-center justify-between shrink-0">
    <div class="flex items-center gap-3">
      <div class="w-8 h-8 rounded-lg bg-emerald-600 text-white font-bold flex items-center justify-center shadow-sm">P</div>
      <div>
        <span class="font-bold text-lg tracking-tight text-slate-900">Pushp<span class="text-emerald-600">Check</span></span>
        <span class="ml-2 text-xs text-slate-400 hidden sm:inline">check.pushparajpal.in • v3.2 Free-Tier Cloud Engine</span>
      </div>
    </div>
    <div class="flex items-center gap-2 text-xs">
      <span id="engineBadge" class="px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium">
        Loading engine status...
      </span>
    </div>
  </header>

  <div class="flex flex-1 overflow-hidden">
    <aside class="w-16 md:w-56 bg-white border-r border-slate-200 flex flex-col py-3 shrink-0 select-none">
      <button onclick="switchTool('plagiarism')" id="nav-plagiarism" class="nav-btn active flex items-center gap-3 px-4 py-3 text-sm text-slate-600 hover:bg-slate-50 transition">
        <span class="text-lg">🔍</span><span class="hidden md:inline">Plagiarism Checker</span>
      </button>
      <button onclick="switchTool('ai')" id="nav-ai" class="nav-btn flex items-center gap-3 px-4 py-3 text-sm text-slate-600 hover:bg-slate-50 transition">
        <span class="text-lg">🤖</span><span class="hidden md:inline">AI Content Detector</span>
      </button>
      <button onclick="switchTool('paraphraser')" id="nav-paraphraser" class="nav-btn flex items-center gap-3 px-4 py-3 text-sm text-slate-600 hover:bg-slate-50 transition">
        <span class="text-lg">🔄</span><span class="hidden md:inline">Paraphraser</span>
      </button>
      <button onclick="switchTool('humanizer')" id="nav-humanizer" class="nav-btn flex items-center gap-3 px-4 py-3 text-sm text-slate-600 hover:bg-slate-50 transition">
        <span class="text-lg">✨</span><span class="hidden md:inline">AI Humanizer</span>
      </button>
      <div class="my-2 border-t border-slate-100"></div>
      <button onclick="switchTool('trainer')" id="nav-trainer" class="nav-btn flex items-center gap-3 px-4 py-3 text-sm text-slate-600 hover:bg-slate-50 transition">
        <span class="text-lg">🧠</span><span class="hidden md:inline">Train Turnitin PDF</span>
      </button>
    </aside>

    <main class="flex-1 flex flex-col lg:flex-row overflow-hidden">
      <section class="flex-1 flex flex-col bg-white m-3 rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div class="px-4 py-2.5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2 bg-slate-50/70">
          <div class="flex items-center gap-2">
            <label class="cursor-pointer inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50">
              <span>📄 Upload .docx</span>
              <input type="file" accept=".docx" class="hidden" onchange="uploadDocx(event)" />
            </label>
            <button onclick="downloadDocx()" class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50">
              <span>⬇️ Export .docx</span>
            </button>
            <span id="wordCount" class="text-xs text-slate-400 ml-1">0 words</span>
          </div>

<div id="modeBar" class="hidden flex flex-wrap items-center gap-1.5 text-xs">
  <button onclick="selectMode('standard', this)" class="m-pill px-2.5 py-1 rounded-full bg-emerald-600 text-white font-medium">Standard</button>
  <button onclick="selectMode('fluency', this)" class="m-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600">Fluency</button>
  <button onclick="selectMode('humanize', this)" class="m-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600">Humanize</button>
  <button onclick="selectMode('formal', this)" class="m-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600">Formal</button>
  <button onclick="selectMode('academic', this)" class="m-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600">Academic</button>
  <button onclick="selectMode('shorten', this)" class="m-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600">Shorten</button>
  <button onclick="selectMode('my_style', this)" class="m-pill px-2.5 py-1 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 font-medium">✍️ My Style</button>
  <div class="flex items-center gap-1.5 ml-2 border-l pl-2 border-slate-200">
    <span class="text-slate-500">Synonyms:</span>
    <select id="synonymLevel" class="border border-slate-200 rounded px-1.5 py-0.5 text-xs bg-white">
      <option value="low">Low</option>
      <option value="medium" selected>Medium</option>
      <option value="high">High</option>
    </select>
  </div>
</div>

<!-- User Style Training Box (sirf My Style / Humanize ke liye) -->
<div id="styleTrainerBox" class="hidden px-4 py-2.5 bg-indigo-50/60 border-b border-indigo-100 space-y-2">
  <div class="flex items-center justify-between">
    <span class="text-xs font-semibold text-indigo-800">Train with Your Own Words / Sentences (Style DNA)</span>
    <span id="styleStatus" class="text-[11px] text-indigo-600">Not trained yet</span>
  </div>
  <textarea id="userStyleInput" rows="2" placeholder="Apne khud ke likhe hue 2-3 English sentences yahan paste karein..."
    class="w-full p-2 text-xs border border-indigo-200 rounded-lg bg-white focus:outline-none focus:border-indigo-400"></textarea>
  <div class="flex items-center justify-between gap-2">
    <input id="freezeWordsInput" type="text" placeholder="Lock words (comma separated): e.g. Geobacter, COD, pH"
      class="flex-1 px-2 py-1 text-xs border border-indigo-200 rounded bg-white" />
    <button onclick="saveMyStyle()" class="px-3 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium">
      Save My Style
    </button>
  </div>
</div>

          <div id="plagFilters" class="flex items-center gap-3 text-xs text-slate-600">
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optBib" checked class="accent-emerald-600" /> Exclude Bibliography</label>
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optQuotes" class="accent-emerald-600" /> Exclude Quotes</label>
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optRepo" class="accent-emerald-600" /> Index in Repo</label>
          </div>
        </div>

        <textarea id="editorBox" oninput="refreshCount()" placeholder="Upload your .docx manuscript or paste your prose here..."
          class="flex-1 w-full p-5 text-sm leading-relaxed text-slate-800 resize-none focus:outline-none"></textarea>

        <div class="px-4 py-3 border-t border-slate-100 bg-white flex items-center justify-between">
          <button onclick="document.getElementById('editorBox').value=''; refreshCount();" class="text-xs text-slate-400 hover:text-slate-600">Clear editor</button>
          <button id="runBtn" onclick="executeTool()"
            class="px-6 py-2 rounded-full bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold shadow-sm transition">
            Scan for Plagiarism
          </button>
        </div>
      </section>

      <section class="w-full lg:w-[45%] flex flex-col bg-white m-3 lg:ml-0 rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div class="px-4 py-3 border-b border-slate-100 flex items-center justify-between bg-slate-50/70">
          <h2 id="rightTitle" class="text-sm font-semibold text-slate-800">Turnitin-Calibrated Similarity Report</h2>
          <span id="loader" class="hidden text-xs text-emerald-600 font-semibold animate-pulse">Running Engine...</span>
        </div>

        <div id="outputPane" class="flex-1 p-5 overflow-y-auto space-y-4 text-sm">
          <div class="text-slate-400 text-center py-16">
            Upload a <code>.docx</code> manuscript or paste text and click the green button to run diagnostics.
          </div>
        </div>
      </section>
    </main>
  </div>

  <script>
    let activeTool = 'plagiarism';
    let rewriteMode = 'Standard';
     async function saveMyStyle() {
  const sample = document.getElementById('userStyleInput').value.trim();
  const status = document.getElementById('styleStatus');
  if (!sample) return alert('Apne 1-2 English sentences pehle likhein.');
  status.textContent = 'Saving...';
  const res = await fetch('/api/paraphrase/train-style', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sample_text: sample })
  });
  const data = await res.json();
  if (res.ok) {
    status.textContent = `✅ Saved! Avg len: ${data.style_dna.avg_sentence_len} words`;
  } else {
    status.textContent = '❌ ' + (data.detail || 'Error');
  }
}

function selectMode(mode, el) {
  rewriteMode = mode;
  document.querySelectorAll('.m-pill').forEach(b => {
    b.className = 'm-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600';
  });
  el.className = mode === 'my_style'
    ? 'm-pill px-2.5 py-1 rounded-full bg-indigo-600 text-white font-medium'
    : 'm-pill px-2.5 py-1 rounded-full bg-emerald-600 text-white font-medium';
  document.getElementById('styleTrainerBox').classList.toggle('hidden', mode !== 'my_style' && mode !== 'humanize');
} 
    function escapeHtml(str) {
      return String(str || '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
    }

    async function syncBadge() {
      try {
        const res = await fetch('/api/config');
        const cfg = await res.json();
        const apis = [cfg.gemini_ready ? 'Gemini' : null, cfg.groq_ready ? 'Groq' : null].filter(Boolean).join('+') || 'Rule Fallback';
        document.getElementById('engineBadge').textContent =
          `Winnowing ${cfg.shingle_size}-gram • ${apis} • Trained: ${cfg.trained_reports} PDF`;
      } catch (e) {
        document.getElementById('engineBadge').textContent = 'Engine Ready';
      }
    }
    syncBadge();

    function refreshCount() {
      const txt = document.getElementById('editorBox').value.trim();
      const count = txt ? txt.split(/\\s+/).length : 0;
      document.getElementById('wordCount').textContent = `${count} words`;
    }

    function selectMode(mode, el) {
      rewriteMode = mode;
      document.querySelectorAll('.m-pill').forEach(b => {
        b.className = 'm-pill px-2.5 py-1 rounded-full bg-slate-100 text-slate-600';
      });
      el.className = 'm-pill px-2.5 py-1 rounded-full bg-emerald-600 text-white font-medium';
    }

    function switchTool(tool) {
      activeTool = tool;
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      document.getElementById('nav-' + tool).classList.add('active');

      const modeBar = document.getElementById('modeBar');
      const plagFilters = document.getElementById('plagFilters');
      const runBtn = document.getElementById('runBtn');
      const title = document.getElementById('rightTitle');
      const out = document.getElementById('outputPane');

      modeBar.classList.toggle('hidden', tool !== 'paraphraser');
      plagFilters.classList.toggle('hidden', tool !== 'plagiarism');

      if (tool === 'plagiarism') {
        title.textContent = 'Turnitin-Calibrated Similarity Report';
        runBtn.textContent = 'Scan for Plagiarism';
        runBtn.classList.remove('hidden');
      } else if (tool === 'ai') {
        title.textContent = 'Sliding-Window AI Detection Report';
        runBtn.textContent = 'Detect AI Content';
        runBtn.classList.remove('hidden');
      } else if (tool === 'paraphraser') {
        title.textContent = 'Paraphrased Output';
        runBtn.textContent = 'Paraphrase Text';
        runBtn.classList.remove('hidden');
      } else if (tool === 'humanizer') {
        title.textContent = 'High-Burstiness Humanized Prose';
        runBtn.textContent = 'Humanize Text';
        runBtn.classList.remove('hidden');
      } else if (tool === 'trainer') {
        title.textContent = 'Train Engine with Turnitin PDF Report';
        runBtn.classList.add('hidden');
        out.innerHTML = `
          <div class="space-y-4">
            <p class="text-xs text-slate-600 leading-relaxed">
              Upload any Turnitin Similarity PDF report. PushpCheck extracts highlighted phrase patterns and calibrates its shingle size and threshold automatically.
            </p>
            <input type="file" id="pdfInput" accept=".pdf" class="block w-full text-xs text-slate-600 file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-emerald-50 file:text-emerald-700 hover:file:bg-emerald-100" />
            <input type="number" id="targetPct" step="0.1" placeholder="Optional: Turnitin % (auto-detected if blank)" class="w-full border border-slate-200 rounded-lg px-3 py-2 text-xs" />
            <button onclick="uploadTurnitinPdf()" class="px-5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold">
              Upload & Train Engine
            </button>
            <div id="trainStatus" class="text-xs"></div>
          </div>`;
      }
    }

    async function uploadDocx(event) {
      const file = event.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch('/api/extract-docx', { method: 'POST', body: fd });
      const data = await res.json();
      if (res.ok) {
        document.getElementById('editorBox').value = data.text;
        refreshCount();
      } else {
        alert(data.detail || 'Failed to read .docx');
      }
    }

    async function downloadDocx() {
      const text = document.getElementById('editorBox').value.trim();
      if (!text) return alert('Editor is empty.');
      const res = await fetch('/api/export-docx', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, filename: 'PushpCheck_Output.docx' }),
      });
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'PushpCheck_Output.docx';
      a.click();
    }

    async function uploadTurnitinPdf() {
      const fileEl = document.getElementById('pdfInput');
      const status = document.getElementById('trainStatus');
      if (!fileEl.files[0]) return alert('Please select a Turnitin PDF report.');
      const fd = new FormData();
      fd.append('file', fileEl.files[0]);
      const tVal = document.getElementById('targetPct').value;
      if (tVal) fd.append('target_similarity', tVal);

      status.textContent = 'Analyzing Turnitin PDF highlights...';
      const res = await fetch('/api/train-turnitin', { method: 'POST', body: fd });
      const data = await res.json();
      if (res.ok) {
        status.innerHTML = `<pre class="bg-slate-50 border border-slate-200 p-3 rounded-lg overflow-x-auto text-[11px]">${escapeHtml(JSON.stringify(data, null, 2))}</pre>`;
        syncBadge();
      } else {
        status.innerHTML = `<span class="text-rose-600">${escapeHtml(data.detail || 'Upload failed')}</span>`;
      }
    }

    async function executeTool() {
      const text = document.getElementById('editorBox').value.trim();
      if (!text) return alert('Please enter or upload text first.');

      const loader = document.getElementById('loader');
      const out = document.getElementById('outputPane');
      loader.classList.remove('hidden');

      try {
        if (activeTool === 'plagiarism') {
          const res = await fetch('/api/plagiarism', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              text,
              exclude_bibliography: document.getElementById('optBib').checked,
              exclude_quotes: document.getElementById('optQuotes').checked,
              index_in_repository: document.getElementById('optRepo').checked,
            }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'Scan failed');
          const sentsHtml = data.sentences.map(s => {
            if (s.status === 'high') return `<span class="hl-high" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span>`;
            if (s.status === 'moderate') return `<span class="hl-moderate" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span>`;
            return escapeHtml(s.text);
          }).join(' ');
          const srcHtml = data.sources.map(src =>
            `<div class="flex justify-between text-xs border-b border-slate-100 py-1"><span class="truncate pr-2">${escapeHtml(src.source)}</span><span class="font-semibold text-rose-600">${src.contribution_pct}%</span></div>`
          ).join('') || '<div class="text-xs text-slate-400">No external overlaps matched.</div>';

          out.innerHTML = `
            <div class="grid grid-cols-3 gap-2 text-center">
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">Similarity</div><div class="text-xl font-bold text-rose-600">${data.similarity_score}%</div></div>
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">Flagged Words</div><div class="text-xl font-bold text-slate-800">${data.flagged_words}</div></div>
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">Total Words</div><div class="text-xl font-bold text-slate-800">${data.total_words}</div></div>
            </div>
            <div><h3 class="text-xs font-semibold text-slate-700 mb-1">Matched Sources</h3>${srcHtml}</div>
            <div class="leading-relaxed text-xs bg-slate-50 p-3 rounded-lg border">${sentsHtml}</div>`;
        } else if (activeTool === 'ai') {
          const res = await fetch('/api/ai-detect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'AI detection failed');
          const sentsHtml = data.sentences.map(s => {
            if (s.label === 'ai') return `<span class="hl-ai" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span>`;
            if (s.label === 'mixed') return `<span class="hl-mixed" title="${escapeHtml(s.reason)}">${escapeHtml(s.text)}</span>`;
            return escapeHtml(s.text);
          }).join(' ');
          out.innerHTML = `
            <div class="grid grid-cols-3 gap-2 text-center">
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">AI Signal</div><div class="text-xl font-bold text-orange-600">${data.ai_score}%</div></div>
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">Burstiness</div><div class="text-xl font-bold text-emerald-600">${data.burstiness}</div></div>
              <div class="bg-slate-50 p-3 rounded-lg border"><div class="text-[11px] text-slate-500">Entropy</div><div class="text-xl font-bold text-sky-600">${data.entropy_index}</div></div>
            </div>
            <div class="leading-relaxed text-xs bg-slate-50 p-3 rounded-lg border">${sentsHtml}</div>`;
        } else if (activeTool === 'paraphraser' || activeTool === 'humanizer') {
          const mode = activeTool === 'humanizer' ? 'humanize' : rewriteMode;
const freezeRaw = document.getElementById('freezeWordsInput')?.value || '';
const freezeWords = freezeRaw.split(',').map(s => s.trim()).filter(Boolean);
const synLevel = document.getElementById('synonymLevel')?.value || 'medium';
const customStyle = document.getElementById('userStyleInput')?.value || '';

const res = await fetch('/api/paraphrase/run', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    text,
    mode,
    synonym_level: synLevel,
    freeze_words: freezeWords,
    custom_style_text: customStyle
  }),
});
const data = await res.json();
if (!res.ok) throw new Error(data.detail || 'Paraphrase failed');
out.innerHTML = `
  <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
    <span class="px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium">${escapeHtml(data.provider)}</span>
    <span class="text-slate-500">Changed: <b class="text-emerald-600">${data.change_percent}%</b> ${data.style_applied ? '• ✅ Style Applied' : ''}</span>
  </div>
  <div id="rewrittenBox" class="p-4 bg-slate-50 border rounded-lg whitespace-pre-wrap text-sm leading-relaxed">${escapeHtml(data.paraphrased_text)}</div>
  <div class="flex gap-2">
    <button onclick="navigator.clipboard.writeText(document.getElementById('rewrittenBox').textContent)" class="px-3 py-1.5 rounded-lg bg-slate-800 text-white text-xs">Copy Output</button>
    <button onclick="document.getElementById('editorBox').value=document.getElementById('rewrittenBox').textContent; refreshCount();" class="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs">Replace in Editor</button>
  </div>`;
          const res = await fetch('/api/rewrite', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text, mode }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'Rewrite failed');
          out.innerHTML = `
            <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span class="px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium">${escapeHtml(data.provider)}</span>
              <span class="text-slate-500">AI Score: <b>${data.before_ai_score}%</b> → <b class="text-emerald-600">${data.after_ai_score}%</b></span>
            </div>
            <div id="rewrittenBox" class="p-4 bg-slate-50 border rounded-lg whitespace-pre-wrap text-sm leading-relaxed">${escapeHtml(data.rewritten_text)}</div>
            <div class="flex gap-2">
              <button onclick="navigator.clipboard.writeText(document.getElementById('rewrittenBox').textContent)" class="px-3 py-1.5 rounded-lg bg-slate-800 text-white text-xs">Copy Output</button>
              <button onclick="document.getElementById('editorBox').value=document.getElementById('rewrittenBox').textContent; refreshCount();" class="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs">Replace in Editor</button>
            </div>`;
        }
      } catch (err) {
        out.innerHTML = `<div class="text-rose-600 text-xs p-3 bg-rose-50 border border-rose-200 rounded-lg">Error: ${escapeHtml(err.message)}</div>`;
      } finally {
        loader.classList.add('hidden');
      }
    }
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTMLResponse(content=UI_HTML)
