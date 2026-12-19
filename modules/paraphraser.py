import os
import re
from typing import List, Dict, Any
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/paraphrase", tags=["Paraphraser"])

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

MODE_PROMPTS = {
    "standard": "Rewrite clearly while keeping the exact meaning, natural flow, and balanced vocabulary.",
    "fluency": "Improve grammar, clarity, and readability with minimal structural changes.",
    "academic": "Rewrite in formal, publication-grade academic tone suitable for research papers and PhD theses. Avoid casual phrasing.",
    "simple": "Simplify complex sentences into clear, easy-to-read English using shorter sentences.",
    "shorten": "Condense the text cleanly without losing any core fact, number, or citation.",
    "expand": "Elaborate clearly with richer explanation and smooth transitions while staying faithful to the source facts.",
    "creative": "Use fresh sentence structures and varied phrasing for maximum originality.",
}

class ParaphraseReq(BaseModel):
    text: str
    mode: str = "academic"          # standard | fluency | academic | simple | shorten | expand | creative
    synonym_level: str = "medium"   # low | medium | high
    freeze_words: List[str] = []    # e.g. ["Geobacter", "COD", "EIS"]

def protect_tokens(text: str, freeze_words: List[str]):
    """Citations [1], [1-3], numbers/units aur freeze_words ko lock karta hai taaki meaning na bigde."""
    placeholders: Dict[str, str] = {}
    counter = 0

    def stash(match):
        nonlocal counter
        key = f"__LOCK_{counter}__"
        placeholders[key] = match.group(0)
        counter += 1
        return key

    # Citations like [1], [3, 5], [10–12]
    protected = re.sub(r"\[[\d,\s–-]+\]", stash, text)

    # Custom freeze words (case-insensitive whole word)
    for w in freeze_words:
        w = w.strip()
        if w:
            protected = re.sub(rf"\b{re.escape(w)}\b", stash, protected, flags=re.IGNORECASE)

    return protected, placeholders

def restore_tokens(text: str, placeholders: Dict[str, str]) -> str:
    for key, val in placeholders.items():
        text = text.replace(key, val)
    return text

async def call_free_llm(system_prompt: str, user_prompt: str, temperature: float) -> str:
    async with httpx.AsyncClient(timeout=40.0) as client:
        # 1. Gemini (Free Tier)
        if GEMINI_API_KEY:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": temperature},
            }
            try:
                r = await client.post(url, json=payload)
                if r.status_code == 200:
                    return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception:
                pass

        # 2. Groq Failover (Free Tier)
        if GROQ_API_KEY:
            url = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
            payload = {
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
            }
            try:
                r = await client.post(url, headers=headers, json=payload)
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"].strip()
            except Exception:
                pass

    raise HTTPException(
        status_code=503,
        detail="GEMINI_API_KEY ya GROQ_API_KEY missing/rate-limited hai.",
    )

@router.post("/run")
async def run_paraphrase(req: ParaphraseReq):
    raw_text = req.text.strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Text khali nahi ho sakta.")

    mode_rule = MODE_PROMPTS.get(req.mode, MODE_PROMPTS["standard"])
    temp_map = {"low": 0.35, "medium": 0.65, "high": 0.88}
    temperature = temp_map.get(req.synonym_level, 0.65)

    protected_text, placeholders = protect_tokens(raw_text, req.freeze_words)

    sys_prompt = f"""You are Citeloom Paraphraser (QuillBot-style engine).
Mode: {req.mode.upper()} — {mode_rule}
Synonym/Change intensity: {req.synonym_level.upper()}.

Strict Rules:
1. Keep every placeholder like __LOCK_0__, __LOCK_1__ EXACTLY as-is without modifying or deleting it.
2. Preserve all numbers, units, equations, and factual meaning accurately.
3. Return ONLY the rewritten text—no intro, no quotes, no explanation."""

    rewritten = await call_free_llm(sys_prompt, protected_text, temperature)
    final_text = restore_tokens(rewritten, placeholders)

    orig_words = len(raw_text.split())
    new_words = len(final_text.split())
    orig_set = set(re.findall(r"\w+", raw_text.lower()))
    new_set = set(re.findall(r"\w+", final_text.lower()))
    changed_ratio = round((1 - (len(orig_set & new_set) / max(len(orig_set), 1))) * 100, 1)

    return {
        "mode": req.mode,
        "synonym_level": req.synonym_level,
        "original_word_count": orig_words,
        "paraphrased_word_count": new_words,
        "change_percent": changed_ratio,
        "paraphrased_text": final_text,
    }
