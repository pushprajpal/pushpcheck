import os
import re
import io
import hashlib
from typing import List
import numpy as np
import docx
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse

app = FastAPI(title="PushpCheck | Academic AI & Similarity Verifier")

# Default sensitivity (can also be overridden via Render Environment Variables)
DEFAULT_AI_THRESHOLD = float(os.getenv("AI_THRESHOLD", "0.55"))
DEFAULT_KGRAM = int(os.getenv("KGRAM_SIZE", "6"))

AI_CLICHE_PATTERNS = [
    r'\bdelve\b', r'\btapestry\b', r'\btestament\b', r'\bpivotal\b',
    r'\bbridge[s]?\s+those\b', r'\bthree\s+core\s+takeaways\b',
    r'\bstands\s+out\b', r'\bcomprehensive\s+overview\b', r'\bin\s+conclusion\b',
    r'\bmoreover,\b', r'\bfurthermore,\b', r'\bconsequently,\b'
]

def extract_text_from_docx(file_bytes: bytes, exclude_bib: bool = True) -> str:
    doc = docx.Document(io.BytesIO(file_bytes))
    paras = []
    for p in doc.paragraphs:
        txt = p.text.strip()
        if not txt:
            continue
        if exclude_bib and txt.lower() in ("references", "declarations", "acknowledgments", "bibliography"):
            break
        if len(txt.split()) >= 12 and not txt.startswith(("Fig.", "Table ")):
            paras.append(txt)
    return "\n\n".join(paras)

def split_sentences(text: str) -> List[str]:
    cleaned = re.sub(r'\[[\d,\s–-]+\]', '', text)
    sents = re.split(r'(?<=[.!?])\s+(?=[A-Z])', cleaned)
    return [s.strip() for s in sents if len(s.split()) >= 5]

def analyze_ai_writing(text: str, threshold: float = DEFAULT_AI_THRESHOLD, window_size: int = 5, step: int = 2):
    sentences = split_sentences(text)
    if not sentences:
        return 0.0, []

    windows = [sentences] if len(sentences) < window_size else [
        sentences[i:i + window_size] for i in range(0, len(sentences) - window_size + 1, step)
    ]
    sentence_scores = {i: [] for i in range(len(sentences))}

    for w_idx, win in enumerate(windows):
        lengths = [len(s.split()) for s in win]
        cv_len = np.std(lengths) / (np.mean(lengths) + 1e-6)

        starters = [s.split()[0].lower() for s in win if s.split()]
        starter_div = len(set(starters)) / max(1, len(starters))

        joined = " ".join(win).lower()
        cliches = sum(len(re.findall(p, joined)) for p in AI_CLICHE_PATTERNS)

        burstiness_risk = max(0.0, min(1.0, (0.42 - cv_len) / 0.30))
        starter_risk = max(0.0, min(1.0, (0.85 - starter_div) / 0.45))
        cliche_risk = min(1.0, cliches * 0.25)

        prob = 0.55 * burstiness_risk + 0.25 * starter_risk + 0.20 * cliche_risk
        start_i = w_idx * step if len(sentences) >= window_size else 0
        for off in range(len(win)):
            sentence_scores[start_i + off].append(prob)

    flagged_words, total_words = 0, 0
    results = []
    for i, s in enumerate(sentences):
        wc = len(s.split())
        total_words += wc
        p = float(np.mean(sentence_scores[i])) if sentence_scores[i] else 0.0
        is_ai = p >= threshold
        if is_ai:
            flagged_words += wc
        results.append({"sentence": s, "prob": round(p * 100, 1), "flagged": is_ai})

    ai_pct = round((flagged_words / max(1, total_words)) * 100, 1)
    return ai_pct, results

def winnow_hashes(text: str, k: int = DEFAULT_KGRAM, w: int = 4):
    tokens = re.findall(r'[a-z0-9]+', text.lower())
    if len(tokens) < k:
        return set()
    shingles = [" ".join(tokens[i:i + k]) for i in range(len(tokens) - k + 1)]
    hashes = [int(hashlib.sha1(sh.encode()).hexdigest()[:16], 16) for sh in shingles]
    return {min(hashes[i:i + w]) for i in range(max(1, len(hashes) - w + 1))}

def analyze_similarity(text: str, k: int = DEFAULT_KGRAM):
    target_fp = winnow_hashes(text, k=k)
    if not target_fp or not os.path.isdir("corpus"):
        return 0.0, {}

    matched = set()
    breakdown = {}
    for fname in os.listdir("corpus"):
        fpath = os.path.join("corpus", fname)
        ref_txt = ""
        if fname.endswith(".txt"):
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                ref_txt = f.read()
        elif fname.endswith(".docx"):
            with open(fpath, "rb") as f:
                ref_txt = extract_text_from_docx(f.read(), exclude_bib=True)
        if ref_txt:
            ref_fp = winnow_hashes(ref_txt, k=k)
            overlap = target_fp.intersection(ref_fp)
            if overlap:
                matched.update(overlap)
                breakdown[fname] = round((len(overlap) / len(target_fp)) * 100, 1)

    sim_pct = round((len(matched) / len(target_fp)) * 100, 1)
    return sim_pct, breakdown

HTML_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>PushpCheck | Academic AI & Similarity Verifier</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; background: #f8fafc; color: #0f172a; }
    header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem; }
    .brand { font-size: 1.6rem; font-weight: 800; color: #0f172a; }
    .brand span { color: #0284c7; }
    .badge { background: #e0f2fe; color: #0369a1; padding: 0.25rem 0.65rem; border-radius: 999px; font-size: 0.8rem; font-weight: 600; }
    .card { background: white; padding: 1.5rem; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.05); margin-bottom: 1.5rem; }
    textarea { width: 100%; height: 170px; padding: 0.75rem; border: 1px solid #cbd5e1; border-radius: 6px; font-size: 0.95rem; box-sizing: border-box; }
    .controls { display: flex; flex-wrap: wrap; gap: 1.25rem; align-items: center; margin: 1rem 0; font-size: 0.9rem; }
    button { background: #0284c7; color: white; border: none; padding: 0.75rem 1.5rem; border-radius: 6px; cursor: pointer; font-weight: 600; font-size: 0.95rem; }
    button:hover { background: #0369a1; }
    .metrics { display: flex; gap: 1.5rem; margin-bottom: 1.25rem; }
    .metric-box { flex: 1; padding: 1rem; border-radius: 8px; background: #f1f5f9; text-align: center; }
    .metric-val { font-size: 2rem; font-weight: 800; color: #0284c7; }
    .ai-high { background: #dbeafe; border-bottom: 2px solid #2563eb; padding: 2px 4px; border-radius: 3px; }
    footer { text-align: center; font-size: 0.85rem; color: #64748b; margin-top: 2rem; }
  </style>
</head>
<body>
  <header>
    <div>
      <div class="brand">Pushp<span>Check</span></div>
      <div style="font-size: 0.85rem; color: #475569;">Pre-Submission AI Rhythm & Similarity Diagnostics &bull; check.pushprajpal.in</div>
    </div>
    <span class="badge">v1.0 &bull; Auto-Updatable Engine</span>
  </header>

  <div class="card">
    <form id="checkForm">
      <label><strong>Upload Manuscript (.docx):</strong></label><br>
      <input type="file" id="docxFile" accept=".docx" style="margin-top:0.4rem;" /><br><br>
      <textarea id="rawText" placeholder="Or paste your manuscript prose directly here..."></textarea>
      <div class="controls">
        <label><input type="checkbox" id="excludeBib" checked /> Exclude Bibliography</label>
        <label>AI Sensitivity Threshold:
          <select id="threshold">
            <option value="0.65">Lenient (65%)</option>
            <option value="0.55" selected>Standard (55%)</option>
            <option value="0.45">Strict (45%)</option>
          </select>
        </label>
        <label>Match Span:
          <select id="kgram">
            <option value="5">5-Word Shingles</option>
            <option value="6" selected>6-Word Shingles</option>
            <option value="8">8-Word Shingles</option>
          </select>
        </label>
      </div>
      <button type="submit">Run PushpCheck Scan</button>
    </form>
  </div>

  <div id="results" class="card" style="display:none;">
    <div class="metrics">
      <div class="metric-box"><div>Detected AI Prose</div><div class="metric-val" id="aiScore">0%</div></div>
      <div class="metric-box"><div>Repository Similarity</div><div class="metric-val" id="simScore">0%</div></div>
    </div>
    <h3>Sentence-Level Diagnostic View (Blue = High AI Rhythm Predictability)</h3>
    <div id="highlightedText" style="line-height: 1.85;"></div>
  </div>

  <footer>PushpCheck &bull; Hosted on <strong>check.pushprajpal.in</strong></footer>

  <script>
    document.getElementById('checkForm').onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData();
      const file = document.getElementById('docxFile').files[0];
      if (file) fd.append('file', file);
      fd.append('text', document.getElementById('rawText').value);
      fd.append('exclude_bib', document.getElementById('excludeBib').checked);
      fd.append('threshold', document.getElementById('threshold').value);
      fd.append('kgram', document.getElementById('kgram').value);

      const res = await fetch('/analyze', { method: 'POST', body: fd });
      const data = await res.json();
      document.getElementById('results').style.display = 'block';
      document.getElementById('aiScore').innerText = data.ai_score + '%';
      document.getElementById('simScore').innerText = data.sim_score + '%';
      document.getElementById('highlightedText').innerHTML = data.sentences.map(s =>
        s.flagged ? `<span class="ai-high" title="AI Probability: ${s.prob}%">${s.sentence}</span>` : `<span>${s.sentence}</span>`
      ).join(' ');
    };
  </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
def home():
    return HTML_PAGE

@app.post("/analyze")
async def analyze(
    file: UploadFile = File(None),
    text: str = Form(""),
    exclude_bib: bool = Form(True),
    threshold: float = Form(DEFAULT_AI_THRESHOLD),
    kgram: int = Form(DEFAULT_KGRAM),
):
    content = text.strip()
    if file and file.filename.endswith(".docx"):
        content = extract_text_from_docx(await file.read(), exclude_bib=exclude_bib)
    ai_pct, sent_breakdown = analyze_ai_writing(content, threshold=threshold)
    sim_pct, sim_sources = analyze_similarity(content, k=kgram)
    return {"ai_score": ai_pct, "sim_score": sim_pct, "sources": sim_sources, "sentences": sent_breakdown}
