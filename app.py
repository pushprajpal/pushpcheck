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

          <div id="plagFilters" class="flex items-center gap-3 text-xs text-slate-600">
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optBib" checked class="accent-emerald-600" /> Exclude Bibliography</label>
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optQuotes" class="accent-emerald-600" /> Exclude Quotes</label>
            <label class="flex items-center gap-1 cursor-pointer"><input type="checkbox" id="optRepo" class="accent-emerald-600" /> Index in Repo</label>
          </div>
        </div>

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
    let rewriteMode = 'standard';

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

    async function saveMyStyle() {
      const sample = document.getElementById('userStyleInput').value.trim();
      const status = document.getElementById('styleStatus');
      if (!sample) return alert('Apne 1-2 English sentences pehle likhein.');
      status.textContent = 'Saving...';
      try {
        const res = await fetch('/api/paraphrase/train-style', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sample_text: sample })
        });
        const data = await res.json();
        if (res.ok) {
          status.textContent = `Saved! Avg len: ${data.style_dna.avg_sentence_len} words`;
        } else {
          status.textContent = data.detail || 'Error';
        }
      } catch (e) {
        status.textContent = 'Failed to connect';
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

    function switchTool(tool) {
      activeTool = tool;
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      document.getElementById('nav-' + tool).classList.add('active');

      const modeBar = document.getElementById('modeBar');
      const styleBox = document.getElementById('styleTrainerBox');
      const plagFilters = document.getElementById('plagFilters');
      const runBtn = document.getElementById('runBtn');
      const title = document.getElementById('rightTitle');
      const out = document.getElementById('outputPane');

      modeBar.classList.toggle('hidden', tool !== 'paraphraser');
      plagFilters.classList.toggle('hidden', tool !== 'plagiarism');
      styleBox.classList.toggle('hidden', tool !== 'humanizer' && !(tool === 'paraphraser' && (rewriteMode === 'my_style' || rewriteMode === 'humanize')));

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
              <span class="text-slate-500">Changed: <b class="text-emerald-600">${data.change_percent}%</b> ${data.style_applied ? '• Style Applied' : ''}</span>
            </div>
            <div id="rewrittenBox" class="p-4 bg-slate-50 border rounded-lg whitespace-pre-wrap text-sm leading-relaxed">${escapeHtml(data.paraphrased_text)}</div>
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
