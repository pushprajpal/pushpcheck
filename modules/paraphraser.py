import os
import re
import json
import sqlite3
from typing import List, Dict, Any, Optional
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/paraphrase", tags=["Paraphraser"])

DB_PATH = os.getenv("PUSHPCHECK_DB_PATH", "pushpcheck_v3.db")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

MODE_PROMPTS = {
    "standard": "Rewrite clearly while keeping the exact meaning, natural flow, and balanced vocabulary.",
    "fluency": "Improve grammar, clarity, and readability with smooth, natural sentence flow and minimal structural changes.",
    "humanize": (
        "Break uniform AI/LLM cadence completely. Mix short, direct sentences (6-11 words) with longer detailed ones (22-30 words). "
        "NEVER use trailing -ing clauses (avoid ', enabling...', ', flagging...', ', triggering...'). "
        "Ban LLM cliches (moreover, furthermore, delve, pivotal, tapestry, underscores, comprehensive, ironically, despite these risks)."
    ),
    "formal": "Rewrite in polished, professional, and formal English suitable for official reports and business communication.",
    "academic": "Rewrite in formal, publication-grade academic tone suitable for research papers and PhD theses. Avoid casual phrasing.",
    "simple": "Simplify complex sentences into clear, easy-to-read English using shorter sentences.",
    "shorten": "Condense the text cleanly without losing any core fact, number, or citation.",
    "expand": "Elaborate clearly with richer explanation and smooth transitions while staying faithful to the source facts.",
}

def init_style_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_styles (
            user_id TEXT PRIMARY KEY,
            avg_sentence_len REAL NOT NULL DEFAULT 12.0,
            short_ratio REAL NOT NULL DEFAULT 0.5,
            preferred_words TEXT NOT NULL DEFAULT '[]',
            sample_snippet TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

init_style_db()

class TrainStyleReq(BaseModel):
    user_id: str = "default_user"
    sample_text: str

class ParaphraseReq(BaseModel):
    text: str
    mode: str = "standard"           # standard | fluency | humanize | formal | academic | simple | shorten | expand | my_style
    synonym_level: str = "medium"    # low | medium | high
    freeze_words: List[str] = []     # e.g. ["Geobacter", "COD", "EIS"]
    user_id: str = "default_user"
    custom_style_text: str = ""      # Agar user direct tab mein apna sample likhe

def extract_english_style_dna(text: str) -> Dict[str, Any]:
    # Sirf English words/sentences extract karein (local language filter)
    eng_text = re.sub(r"[^a-zA-Z0-9.,!?;:'\"()\-\s]", " ", text)
    eng_text = re.sub(r"\s+", " ", eng_text).strip()
    if not eng_text:
        return {"avg_sentence_len": 12.0, "short_ratio": 0.5, "preferred_words": [], "sample_snippet": ""}

    sents = [s.strip() for s in re.split(r"[.!?]+", eng_text) if len(s.strip().split()) >= 3]
    lengths = [len(s.split()) for s in sents] or [12]
    words = re.findall(r"\b[a-zA-Z]{3,}\b", eng_text.lower())

    ignore = {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
        "have", "has", "not", "but", "you", "your", "can", "will", "all", "one"
    }
    freq: Dict[str, int] = {}
    for w in words:
        if w not in ignore:
            freq[w] = freq.get(w, 0) + 1
    top_words = [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:25]]

    return {
        "avg_sentence_len": round(sum(lengths) / len(lengths), 1),
        "short_ratio": round(sum(1 for l in lengths if l <= 12) / len(lengths), 2),
        "preferred_words": top_words,
        "sample_snippet": eng_text[:600],
    }

def get_saved_style(user_id: str) -> Optional[Dict[str, Any]]:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT avg_sentence_len, short_ratio, preferred_words, sample_snippet FROM user_styles WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "avg_sentence_len": row[0],
        "short_ratio": row[1],
        "preferred_words": json.loads(row[2]),
        "sample_snippet": row[3],
    }

@router.post("/train-style")
async def train_user_style(req: TrainStyleReq):
    if len(req.sample_text.strip().split()) < 5:
        raise HTTPException(status_code=400, detail="Apne kam se kam 5 English shabd ya 1-2 sentences likhein.")
    dna = extract_english_style_dna(req.sample_text)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO user_styles (user_id, avg_sentence_len, short_ratio, preferred_words, sample_snippet)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            avg_sentence_len=excluded.avg_sentence_len,
            short_ratio=excluded.short_ratio,
            preferred_words=excluded.preferred_words,
            sample_snippet=excluded.sample_snippet,
            updated_at=CURRENT_TIMESTAMP
    """, (
        req.user_id,
        dna["avg_sentence_len"],
        dna["short_ratio"],
        json.dumps(dna["preferred_words"]),
        dna["sample_snippet"],
    ))
    conn.commit()
    conn.close()
    return {"status": "Style DNA saved successfully!", "style_dna": dna}

@router.get("/style-profile")
async def get_style_profile(user_id: str = "default_user"):
    dna = get_saved_style(user_id)
    return {"has_style": bool(dna), "style_dna": dna}

def protect_tokens(text: str, freeze_words: List[str]):
    placeholders: Dict[str, str] = {}
    counter = 0

    def stash(match):
        nonlocal counter
        key = f"__LOCK_{counter}__"
        placeholders[key] = match.group(0)
        counter += 1
        return key

    # Citations like [1], [3, 5], [10-12]
    protected = re.sub(r"\[[\d,\s–-]+\]", stash, text)
    for w in freeze_words:
        w = w.strip()
        if w:
            protected = re.sub(rf"\b{re.escape(w)}\b", stash, protected, flags=re.IGNORECASE)
    return protected, placeholders

def restore_tokens(text: str, placeholders: Dict[str, str]) -> str:
    for key, val in placeholders.items():
        text = text.replace(key, val)
    return text

async def call_free_llm(system_prompt: str, user_prompt: str, temperature: float) -> tuple[str, str]:
    errors = []
    async with httpx.AsyncClient(timeout=40.0) as client:
        # 1. Gemini (multiple fallback models)
        if GEMINI_API_KEY:
            gemini_models = [
                "gemini-2.5-flash-lite",
                "gemini-2.0-flash",
                "gemini-1.5-flash",
            ]
            for g_model in gemini_models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": temperature, "topP": 0.92},
                }
                try:
                    r = await client.post(url, json=payload)
                    if r.status_code == 200:
                        text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                        if text:
                            return text, f"Gemini ({g_model})"
                    errors.append(f"Gemini({g_model}) {r.status_code}")
                except Exception as e:
                    errors.append(f"Gemini({g_model}) err: {str(e)[:60]}")
        else:
            errors.append("GEMINI_API_KEY not loaded")

        # 2. Groq (multiple fallback models)
        if GROQ_API_KEY:
            groq_models = [
                "llama-3.1-8b-instant",
                "llama3-8b-8192",
                "mixtral-8x7b-32768",
            ]
            headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
            for m in groq_models:
                payload = {
                    "model": m,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "top_p": 0.92,
                }
                try:
                    r = await client.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload)
                    if r.status_code == 200:
                        text = r.json()["choices"][0]["message"]["content"].strip()
                        if text:
                            return text, f"Groq ({m})"
                    errors.append(f"Groq({m}) {r.status_code}")
                except Exception as e:
                    errors.append(f"Groq({m}) err: {str(e)[:60]}")
        else:
            errors.append("GROQ_API_KEY not loaded")

    raise HTTPException(status_code=503, detail=" | ".join(errors))
@router.post("/run")
async def run_paraphrase(req: ParaphraseReq):
    raw_text = req.text.strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Text khali nahi ho sakta.")

    mode_key = req.mode.lower()
    mode_rule = MODE_PROMPTS.get(mode_key, MODE_PROMPTS["standard"])
    temp_map = {"low": 0.35, "medium": 0.65, "high": 0.88}
    temperature = temp_map.get(req.synonym_level.lower(), 0.65)
    if mode_key in ("humanize", "my_style"):
        temperature = max(temperature, 0.85)

    # User ka Style DNA load karein (agar custom_style_text diya ho ya DB mein saved ho)
    style_dna = None
    if req.custom_style_text.strip():
        style_dna = extract_english_style_dna(req.custom_style_text)
    else:
        style_dna = get_saved_style(req.user_id)

    style_block = ""
    if style_dna and (mode_key in ("my_style", "humanize") or style_dna.get("sample_snippet")):
        pref_words = ", ".join(style_dna.get("preferred_words", [])[:15]) or "simple, direct English"
        style_block = f"""
USER'S PERSONAL WRITING STYLE DNA (Follow this tone & rhythm):
- Target average sentence length: ~{style_dna['avg_sentence_len']} words (short sentences ratio: {style_dna['short_ratio']}).
- Preferred English vocabulary flavor: {pref_words}.
- Sample of author's real voice: \"\"\"{style_dna['sample_snippet']}\"\"\"
"""

    protected_text, placeholders = protect_tokens(raw_text, req.freeze_words)

    sys_prompt = f"""You are Citeloom Paraphraser (QuillBot-style engine with Personal Author Style Cloning).
Mode: {mode_key.upper()} — {mode_rule}
Synonym/Change intensity: {req.synonym_level.upper()}.
{style_block}

STRICT RULES:
1. Keep every placeholder like __LOCK_0__, __LOCK_1__ EXACTLY as-is without modifying or deleting it.
2. Preserve 100% of numbers, units, equations, and factual meaning accurately.
3. Restructure sentences naturally to eliminate plagiarism n-gram overlap and uniform AI detection patterns.
4. Return ONLY the rewritten text—no intro, no quotes, no explanation."""

    rewritten, provider = await call_free_llm(sys_prompt, protected_text, temperature)
    final_text = restore_tokens(rewritten, placeholders)

    orig_words = len(raw_text.split())
    new_words = len(final_text.split())
    orig_set = set(re.findall(r"\w+", raw_text.lower()))
    new_set = set(re.findall(r"\w+", final_text.lower()))
    changed_ratio = round((1 - (len(orig_set & new_set) / max(len(orig_set), 1))) * 100, 1)

    return {
        "mode": mode_key,
        "provider": provider,
        "style_applied": bool(style_dna),
        "synonym_level": req.synonym_level,
        "original_word_count": orig_words,
        "paraphrased_word_count": new_words,
        "change_percent": changed_ratio,
        "paraphrased_text": final_text,
    }
