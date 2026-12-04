import os
import re
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from turnitin_engine import (
    AI_CLICHES,
    analyze_ai_content,
    extract_docx_text,
    get_config,
    init_db,
    run_plagiarism_scan,
    train_from_turnitin_pdf,
)

app = FastAPI(title="PushpCheck Diagnostics Suite", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()


class TextScanRequest(BaseModel):
    text: str
    exclude_bibliography: bool = True
    exclude_quotes: bool = False
    index_in_repository: bool = False
    title: str = "Untitled Manuscript"


class RewriteRequest(BaseModel):
    text: str
    mode: str = "Academic"  # Standard, Academic, Fluency, Formal, Shorten, Humanize


def fallback_rewrite(text: str, mode: str) -> str:
    """Deterministic fallback rewriter when GEMINI_API_KEY is not configured."""
    out = text
    replacements = {
        "utilize": "use",
        "demonstrates": "shows",
        "furthermore,": "in addition,",
        "moreover,": "beyond this,",
        "in conclusion,": "overall,",
        "crucial role": "key part",
        "delve into": "examine",
        "comprehensive": "detailed",
        "facilitate": "support",
        "subsequently": "later",
    }
    for k, v in replacements.items():
        out = re.sub(rf"\b{re.escape(k)}\b", v, out, flags=re.IGNORECASE)
    if mode == "Shorten":
        sents = re.split(r"(?<=[.!?])\s+", out)
        out = " ".join(s for i, s in enumerate(sents) if i % 3 != 2 or len(sents) <= 2)
    return out


def llm_rewrite(text: str, mode: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return fallback_rewrite(text, mode)

    from google import genai
    client = genai.Client(api_key=api_key)

    if mode == "Humanize":
        prompt = (
            "Rewrite the following academic/professional text so it reads like authentic human writing "
            "while preserving 100% of its factual meaning and technical accuracy. "
            "Vary sentence lengths markedly (mix short 7-word sentences with multi-clause 24-word sentences), "
            "eliminate generic AI clichés (such as delve, tapestry, pivotal, moreover, underscores), "
            "and use natural active-to-passive transitions. Return ONLY the rewritten text.\n\n"
            f"TEXT:\n{text}"
        )
    else:
        prompt = (
            f"Paraphrase the following text in '{mode}' style. Preserve all facts, citations, and domain terms "
            "while restructuring syntax so it avoids verbatim n-gram overlap. Return ONLY the paraphrased text.\n\n"
            f"TEXT:\n{text}"
        )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    return (response.text or "").strip() or fallback_rewrite(text, mode)


@app.post("/api/extract-docx")
async def api_extract_docx(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Please upload a valid .docx manuscript.")
    data = await file.read()
    text = extract_docx_text(data)
    return {"filename": file.filename, "text": text, "word_count": len(text.split())}


@app.post("/api/plagiarism")
async def api_plagiarism(req: TextScanRequest):
    if len(req.text.strip().split()) < 10:
        raise HTTPException(status_code=400, detail="Enter at least 10 words to scan.")
    return await run_plagiarism_scan(
        text=req.text,
        exclude_bib=req.exclude_bibliography,
        exclude_quotes=req.exclude_quotes,
        index_document=req.index_in_repository,
        doc_title=req.title,
    )


@app.post("/api/ai-detect")
async def api_ai_detect(req: TextScanRequest):
    if len(req.text.strip().split()) < 10:
        raise HTTPException(status_code=400, detail="Enter at least 10 words for AI detection.")
    return analyze_ai_content(req.text)


@app.post("/api/rewrite")
async def api_rewrite(req: RewriteRequest):
    if len(req.text.strip().split()) < 5:
        raise HTTPException(status_code=400, detail="Enter text to rewrite.")

    before_ai = analyze_ai_content(req.text)
    rewritten = llm_rewrite(req.text, req.mode)
    after_ai = analyze_ai_content(rewritten)

    # Self-verifying loop for AI Humanizer: if AI score stays >= 35%, run a second cadence pass
    if req.mode == "Humanize" and after_ai["ai_score"] >= 35.0 and os.getenv("GEMINI_API_KEY"):
        rewritten = llm_rewrite(rewritten, "Humanize")
        after_ai = analyze_ai_content(rewritten)

    return {
        "mode": req.mode,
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
        raise HTTPException(status_code=400, detail="Please upload a Turnitin similarity report in .pdf format.")
    pdf_bytes = await file.read()
    result = train_from_turnitin_pdf(pdf_bytes, target_similarity=target_similarity)
    return result


@app.get("/api/config")
async def api_config():
    return get_config()


os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def root():
    return FileResponse("static/index.html")
