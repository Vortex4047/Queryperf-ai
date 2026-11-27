(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const samples = {
    ecommerce: {
      schema: `CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, created_at DATETIME);\nCREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, order_date DATE NOT NULL, total_amount DECIMAL(10,2), status TEXT);`,
      query: `SELECT *\nFROM customers c\nLEFT JOIN orders o ON c.customer_id = o.customer_id\nWHERE strftime('%Y', o.order_date) = '2025'\n  AND o.status LIKE '%DELIVERED%'\nORDER BY o.total_amount DESC;`
    },
    subquery: {
      schema: `CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, email TEXT);\nCREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, order_date DATE, total_amount REAL, status TEXT);`,
      query: `SELECT c.customer_id, c.name,\n  (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.customer_id) AS order_count\nFROM customers c\nWHERE c.customer_id IN (SELECT customer_id FROM orders WHERE total_amount > 100);`
    },
    wildcard: {
      schema: `CREATE TABLE products (product_id INTEGER PRIMARY KEY, title TEXT, category TEXT, price REAL);`,
      query: `SELECT * FROM products\nWHERE title LIKE '%phone%'\n   OR category LIKE '%electronics%'\nORDER BY price DESC;`
    }
  };
  let current = null, activeEditor = 'query', activeView = 'overview', running = false;
  const query = $('#queryInput'), schema = $('#schemaInput');
  let completionSchema = null, completionItems = [], completionVisibleItems = [], completionSelection = 0;
  query.value = samples.ecommerce.query; schema.value = samples.ecommerce.schema;
  const workspaceKey = 'queryperf.workspaceDraft';
  let draftTimer;
  function readWorkspaceDraft() {
    try {
      const draft = JSON.parse(sessionStorage.getItem(workspaceKey) || 'null');
      if (!draft || typeof draft.query !== 'string' || typeof draft.schema !== 'string') return false;
      query.value = draft.query; schema.value = draft.schema;
      $('#engineSelect').value = ['sqlite','postgres','mysql'].includes(draft.engine) ? draft.engine : 'sqlite';
      $('#workloadProfile').value = ['uniform','pareto_skewed','bursty_timeseries','high_cardinality'].includes(draft.workload) ? draft.workload : 'uniform';
      $('#scaleMultiplier').value = ['0.5','1','2','5','10'].includes(String(draft.scale)) ? String(draft.scale) : '1';
      return true;
    } catch (_) { return false; }
  }
  function saveWorkspaceDraft() {
    $('#draftStatus').textContent = 'Saving…';
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => {
      try {
        sessionStorage.setItem(workspaceKey, JSON.stringify({query:query.value,schema:schema.value,engine:$('#engineSelect').value,workload:$('#workloadProfile').value,scale:$('#scaleMultiplier').value,savedAt:Date.now()}));
        $('#draftStatus').textContent = 'Saved in this tab';
      } catch (_) { $('#draftStatus').textContent = 'Save unavailable'; }
    }, 350);
  }
  readWorkspaceDraft();

  function toast(message, error = false) {
    const region = $('#toastRegion'); region.innerHTML = `<div class="toast ${error ? 'error' : ''}">${esc(message)}</div>`;
    setTimeout(() => { region.innerHTML = ''; }, 3300);
  }
  function editorStats() {
    const el = activeEditor === 'query' ? query : schema;
    const lines = el.value ? el.value.split('\n').length : 1;
    $('#editorStats').textContent = `${lines} ${lines === 1 ? 'line' : 'lines'}`;
    $('#editorGutter').textContent = String(lines).padStart(2, '0');
  }
  function setEditor(which) {
    activeEditor = which;
    hideCompletions();
    query.classList.toggle('is-hidden', which !== 'query'); schema.classList.toggle('is-hidden', which !== 'schema');
    $$('[data-editor]').forEach(b => b.classList.toggle('active', b.dataset.editor === which)); editorStats();
  }
  async function showCompletions() {
    if (activeEditor !== 'query') { setEditor('query'); query.focus(); }
    const schemaText = schema.value.trim();
    if (!schemaText) { toast('Add a schema before requesting SQL hints.', true); return; }
    try {
      if (completionSchema !== schemaText) {
        const data = await api('/api/schema-completions', {ddl_schema:schema.value,slow_query:query.value.trim().length >= 6 ? query.value : 'SELECT 1;'});
        if (schema.value.trim() !== schemaText) return;
        completionItems = [
          ...Object.entries(data.tables || {}).flatMap(([table, columns]) => [
            {value:table,kind:'TABLE'},
            ...columns.flatMap(column => [{value:column,kind:'COLUMN'},{value:`${table}.${column}`,kind:'COLUMN'}]),
          ]),
          ...(data.keywords || []).map(value => ({value,kind:'KEYWORD'})),
        ].filter((item,index,all) => all.findIndex(candidate => candidate.value.toLowerCase() === item.value.toLowerCase()) === index);
        completionSchema = schemaText;
      }
      const caret = query.selectionStart;
      const before = query.value.slice(0, caret);
      const token = before.match(/[A-Za-z0-9_$.]+$/)?.[0]?.toLowerCase() || '';
      let matches = completionItems.filter(item => !token || item.value.toLowerCase().startsWith(token));
      if (!matches.length && token) matches = completionItems;
      completionVisibleItems = matches.slice(0, 24);
      completionSelection = 0;
      renderCompletions();
    } catch (error) { toast(`Could not load schema hints: ${error.message}`, true); }
  }
  function renderCompletions() {
    const menu = $('#completionMenu');
    if (!completionVisibleItems.length) { hideCompletions(); toast('No schema hints are available.', true); return; }
    menu.innerHTML = `<div class="completion-heading">SCHEMA HINTS <span>↑ ↓ SELECT · ENTER APPLY · ESC CLOSE</span></div>${completionVisibleItems.map((item,index) => `<button class="completion-item ${index === completionSelection ? 'selected' : ''}" role="option" aria-selected="${index === completionSelection}" data-completion-index="${index}"><span>${esc(item.value)}</span><small>${esc(item.kind)}</small></button>`).join('')}`;
    menu.classList.remove('is-hidden');
  }
  function hideCompletions() { $('#completionMenu').classList.add('is-hidden'); }
  function applyCompletion(index) {
    const item = completionVisibleItems[index]; if (!item) return;
    const caret = query.selectionStart;
    const startText = query.value.slice(0, caret);
    const endText = query.value.slice(caret);
    const start = startText.search(/[A-Za-z0-9_$.]+$/) < 0 ? caret : startText.search(/[A-Za-z0-9_$.]+$/);
    const suffixLength = endText.match(/^[A-Za-z0-9_$.]*/)?.[0].length || 0;
    query.setRangeText(`${item.value} `, start, caret + suffixLength, 'end');
    hideCompletions(); query.focus(); editorStats(); saveWorkspaceDraft();
  }
  function setView(which) {
    activeView = which;
    $$('.result-tabs button').forEach(b => b.classList.toggle('selected', b.dataset.view === which));
    if (current) renderCurrent();
  }
  function prettyMs(value) { return `${Number(value || 0).toFixed(Number(value) < 10 ? 2 : 1)} ms`; }
  function metric(label, value, note, good = false) {
    return `<div class="metric"><div class="metric-label">${esc(label)}</div><div class="metric-value ${good ? 'good' : ''}">${esc(value)}</div><div class="metric-note">${esc(note)}</div></div>`;
  }
  function codeBlock(sql, lang = 'SQL') {
    return `<div class="code-head"><span>${esc(lang)} / READ ONLY</span><button class="copy-button" data-copy="${encodeURIComponent(sql || '')}">Copy</button></div><pre>${esc(sql || 'No query returned.')}</pre>`;
  }
  function nodeText(node, depth = 0) {
    if (!node) return '';
    const line = `${'  '.repeat(depth)}${node.name || node.operation_type}${node.table ? ` · ${node.table}` : ''}${node.index_name ? ` · ${node.index_name}` : ''}${node.rows_est ? ` · ~${node.rows_est} rows` : ''}`;
    return [line, ...(node.children || []).map(child => nodeText(child, depth + 1))].join('\n');
  }
  function header(title, meta = '') { return `<div class="block-title">${esc(title)}<span>${esc(meta)}</span></div>`; }
  function overview(data) {
    const patterns = data.detected_anti_patterns || [];
    const safe = data.semantic_equivalence;
    return `<div class="result-summary">${metric('BASELINE', prettyMs(data.original_ms), `${data.original_metrics?.rows_returned ?? 0} rows returned`)}${metric('OPTIMIZED', prettyMs(data.optimized_ms), `${data.speedup_factor || 'measured'} vs baseline`, data.optimized_ms <= data.original_ms)}${metric('QUERY HEALTH', `${data.health_score_optimized ?? '—'} / 100`, `${data.analysis_engine || 'Analysis engine'}`)}</div>
      ${data.regression_alert?.regression_detected ? `<div class="notice error-box">Regression detected: ${esc(data.regression_alert.message || 'This run is slower than a previous measurement.')}</div>` : ''}
      <div class="result-block">${header('What changed', 'MEASURED RUN')}<div class="block-body"><div class="summary-text">${esc(data.key_takeaway || data.bottleneck_analysis || 'Analysis completed.')}</div><div class="summary-text" style="margin-top:9px">${esc(data.bottleneck_analysis || '')}</div></div></div>
      <div class="result-columns"><div class="result-block">${header('Optimization check', 'SEMANTIC EQUIVALENCE')}<div class="block-body"><span class="tag ${safe?.is_equivalent ? 'good' : safe ? 'bad' : 'warn'}">${safe ? (safe.is_equivalent ? 'RESULTS MATCH' : 'REVIEW DIFFERENCES') : 'NOT VERIFIED'}</span><div class="summary-text" style="margin-top:9px">${esc(safe?.explanation || 'Review the candidate and run equivalence verification before applying it.')}</div></div></div><div class="result-block">${header('Detected patterns', `${patterns.length} FINDINGS`)}<div class="block-body">${patterns.length ? patterns.slice(0, 4).map(p => `<div style="display:flex;justify-content:space-between;gap:12px;padding:5px 0"><span>${esc(p.pattern_name)}</span><span class="tag ${String(p.severity).toLowerCase() === 'critical' ? 'bad' : 'warn'}">${esc(p.severity)}</span></div>`).join('') : '<span class="summary-text">No query patterns were flagged.</span>'}</div></div></div>
      <div class="result-block">${header('Suggested query', 'CANDIDATE / INSPECT BEFORE USE')}${codeBlock(data.optimized_query)}</div>
      <div class="result-block">${header('Index recommendations', `${(data.index_recommendations || []).length} SUGGESTIONS`)}<div class="block-body">${(data.index_recommendations || []).length ? data.index_recommendations.map(x => `<div style="padding:7px 0;border-bottom:1px solid var(--line)"><div class="source-label">${esc(x.reason)}</div><div style="margin-top:7px">${esc(x.index_command)}</div></div>`).join('') : '<span class="summary-text">No indexes recommended for this query.</span>'}${data.migrations?.length ? `<button class="tool-inline-button" data-open-migrations>Review / export migration scripts ↗</button>` : ''}</div></div>`;
  }
  function plans(data) {
    return `<div class="result-columns"><div class="result-block">${header('Original plan', 'BEFORE')}<div class="plan-tree block-body">${esc(nodeText(data.visual_plan_original) || data.original_execution_plan)}</div></div><div class="result-block">${header('Optimized plan', 'AFTER')}<div class="plan-tree block-body">${esc(nodeText(data.visual_plan_optimized) || data.optimized_execution_plan)}</div></div></div><div class="result-block">${header('Plan interpretation', 'ENGINE OUTPUT')}<div class="block-body summary-text">${esc(data.original_plan_summary || 'Plan captured from the analysis engine.')}</div></div>`;
  }
  function rewrites(data) {
    const rows = data.rewrite_candidates || [];
    const indexes = data.index_advisor || [];
    return `<div class="result-block">${header('Candidate rewrites', `${rows.length} MEASURED`)}${rows.length ? `<table class="data-table"><thead><tr><th>STRATEGY</th><th>PLAN / RESULT</th><th class="num">TIME</th><th class="num">CHANGE</th></tr></thead><tbody>${rows.map(r => `<tr><td>${esc(r.title || r.strategy)}${r.is_best ? ' <span class="tag good">BEST</span>' : ''}</td><td>${esc(r.plan_summary || '')}</td><td class="num">${prettyMs(r.execution_ms)}</td><td class="num">${Number(r.speedup_percent || 0).toFixed(1)}%</td></tr><tr><td colspan="4" style="padding:0 8px 10px">${codeBlock(r.query)}</td></tr>`).join('')}</tbody></table>` : '<div class="block-body summary-text">No alternative rewrite candidates were produced for this query.</div>'}</div>
      <div class="result-block">${header('Index advisor', `${indexes.length} CANDIDATES`)}${indexes.length ? `<table class="data-table"><thead><tr><th>TABLE / INDEX</th><th>REASON</th><th class="num">BENEFIT</th></tr></thead><tbody>${indexes.map(i => `<tr><td>${esc(i.table)}<br><span class="source-label">${esc(i.command)}</span></td><td>${esc((i.tradeoffs_pros || []).join(', '))}</td><td class="num">${Number(i.estimated_benefit_percent || 0).toFixed(1)}%</td></tr>`).join('')}</tbody></table>` : '<div class="block-body summary-text">No index candidates to compare.</div>'}</div>`;
  }
  function benchmarks(data) {
    const original = data.original_metrics || {}, improved = data.optimized_metrics || {};
    const experiment = data.scientific_experiment;
    return `<div class="result-block">${header('Execution measurements', 'EMPIRICAL / THIS RUN')}<table class="data-table"><thead><tr><th>MEASURE</th><th class="num">ORIGINAL</th><th class="num">OPTIMIZED</th></tr></thead><tbody><tr><td>Execution time</td><td class="num">${prettyMs(original.execution_ms)}</td><td class="num">${prettyMs(improved.execution_ms)}</td></tr><tr><td>CPU time</td><td class="num">${prettyMs(original.cpu_ms)}</td><td class="num">${prettyMs(improved.cpu_ms)}</td></tr><tr><td>Estimated I/O reads</td><td class="num">${original.estimated_io_reads ?? '—'}</td><td class="num">${improved.estimated_io_reads ?? '—'}</td></tr><tr><td>Rows returned</td><td class="num">${original.rows_returned ?? '—'}</td><td class="num">${improved.rows_returned ?? '—'}</td></tr></tbody></table></div>
      <div class="result-block">${header('Benchmark context', 'SANDBOX CONDITIONS')}<div class="block-body summary-text">${esc(data.workload_profile_info?.description || 'Disposable in-memory SQLite database. Timing varies with host load and data volume.')}${data.workload_profile_info ? ` <span class="source-label">${esc(data.workload_profile_info.profile)} / ${data.workload_profile_info.rows_per_table} rows per table</span>` : ''}</div></div>
      ${experiment ? `<div class="result-block">${header('Controlled experiment', `${experiment.iterations} ITERATIONS`)}<div class="block-body summary-text">Control mean ${prettyMs(experiment.control_mean_ms)} · Treatment mean ${prettyMs(experiment.treatment_mean_ms)} · ${esc(experiment.p_value_text)}. ${esc(experiment.conclusion)}</div></div>` : ''}
      ${data.performance_cliff ? `<div class="result-block">${header('Cardinality scaling', data.performance_cliff.cliff_detected ? 'CLIFF DETECTED' : 'NO CLIFF DETECTED')}<div class="block-body summary-text">${esc(data.performance_cliff.explanation)}</div></div>` : ''}`;
  }
  function forensics(data) {
    const complexity = data.complexity_analysis || {}, confidence = data.confidence_breakdown || {};
    const checks = confidence.checks || [];
    return `<div class="result-columns"><div class="result-block">${header('Query shape', `RISK ${complexity.risk_level || '—'}`)}<div class="block-body"><div class="summary-text">${esc(complexity.explanation || 'No complexity analysis available.')}</div><table class="data-table"><tbody><tr><td>Joins</td><td class="num">${complexity.join_count ?? '—'}</td><td>Subqueries</td><td class="num">${complexity.subquery_count ?? '—'}</td></tr><tr><td>Sorts</td><td class="num">${complexity.sort_count ?? '—'}</td><td>Filters</td><td class="num">${complexity.filter_count ?? '—'}</td></tr></tbody></table></div></div><div class="result-block">${header('Confidence', `${confidence.score ?? '—'} / 100`)}<div class="block-body">${checks.length ? checks.map(c => `<div style="padding:7px 0;border-bottom:1px solid var(--line)"><span class="tag ${c.passed ? 'good' : 'warn'}">${c.passed ? 'PASS' : 'CHECK'}</span> &nbsp;${esc(c.label)}<div class="summary-text" style="margin-top:5px">${esc(c.impact || '')}</div></div>`).join('') : '<span class="summary-text">Confidence checks were not returned.</span>'}</div></div></div>
      ${data.root_cause_tree ? `<div class="result-block">${header('Root cause', 'DIAGNOSTIC TREE')}<div class="block-body summary-text"><b>${esc(data.root_cause_tree.title)}</b><br>${esc(data.root_cause_tree.description)}${(data.root_cause_tree.children || []).map(c => `<div style="padding:9px 0 0 14px">↳ ${esc(c.title)} — ${esc(c.description)}</div>`).join('')}</div></div>` : ''}
      ${data.index_overhead ? `<div class="result-block">${header('Index storage trade-off', data.index_overhead.verdict_badge || data.index_overhead.deployment_verdict)}<div class="block-body summary-text">Estimated index footprint ${Number(data.index_overhead.total_index_size_kb || 0).toFixed(1)} KB · Insert overhead ${Number(data.index_overhead.estimated_insert_overhead_percent || 0).toFixed(1)}% · ROI ${Number(data.index_overhead.roi_efficiency_ratio || 0).toFixed(2)}.</div></div>` : ''}`;
  }
  function renderCurrent() {
    if (!current) return;
    const content = {overview: overview, plan: plans, rewrites, benchmarks, forensics}[activeView](current);
    $('#resultViews').innerHTML = content;
    $('#rewriteCount').textContent = String((current.rewrite_candidates || []).length);
  }
  async function api(path, body) {
    const response = await fetch(path, body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || `Request failed (${response.status})`);
    return result;
  }
  async function analyze() {
    if (running) return;
    if (query.value.trim().length < 6 || schema.value.trim().length < 10) { toast('Add a SQL query and schema before running analysis.', true); return; }
    running = true; current = null;
    $('#analyzeBtn').disabled = true; $('#analyzeText').textContent = 'Analyzing…'; $('#emptyState').classList.add('is-hidden'); $('#resultViews').classList.add('is-hidden'); $('#loadingState').classList.remove('is-hidden'); $('#runStatus').textContent = 'RUNNING / building disposable database';
    try {
      const result = await api('/api/optimize', {ddl_schema:schema.value,slow_query:query.value,engine:$('#engineSelect').value,workload_profile:$('#workloadProfile').value,scale_multiplier:Number($('#scaleMultiplier').value)});
      current = result; activeView = 'overview'; $$('.result-tabs button').forEach(b => b.classList.toggle('selected', b.dataset.view === activeView));
      $('#loadingState').classList.add('is-hidden'); $('#resultViews').classList.remove('is-hidden'); renderCurrent();
      $('#runStatus').textContent = `COMPLETE / ${result.analysis_engine || 'analysis engine'} / ${result.query_fingerprint || ''}`;
      $('#exportJson').disabled = false; $('#exportReport').disabled = false;
      $('#resultHeading').textContent = 'Performance report'; refreshHistoryCount();
    } catch (error) {
      $('#loadingState').classList.add('is-hidden'); $('#emptyState').classList.remove('is-hidden'); $('#runStatus').textContent = 'ERROR / analysis did not complete'; toast(error.message, true);
    } finally { running = false; $('#analyzeBtn').disabled = false; $('#analyzeText').textContent = 'Run analysis'; }
  }
  async function refreshHistoryCount() {
    try { const data = await api('/api/history'); $('#historyCount').textContent = data.length ? `(${data.length})` : ''; } catch (_) {}
  }
  async function showHistory() {
    try {
      const rows = await api('/api/history');
      const body = rows.length ? `<div style="overflow:auto"><table class="data-table"><thead><tr><th>QUERY</th><th>LAST RUN</th><th>RUNS</th><th class="num">LATEST TIME</th><th class="num">SPEEDUP</th></tr></thead><tbody>${rows.map(row => `<tr class="hist-row" data-query="${encodeURIComponent(row.query_preview || '')}"><td>${esc(row.query_preview)}</td><td>${esc(row.last_seen)}</td><td class="num">${row.runs}</td><td class="num">${prettyMs(row.execution_ms)}</td><td class="num">${esc(row.latest_speedup)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty-row">No analysis runs recorded yet.</div>';
      openModal('Run history', body);
      $$('.hist-row').forEach(row => row.addEventListener('click', () => { query.value = decodeURIComponent(row.dataset.query); setEditor('query'); closeModal(); editorStats(); saveWorkspaceDraft(); toast('Query loaded from history.'); }));
    } catch (error) { toast(error.message, true); }
  }
  function showToolbox() {
    openModal('Query toolbox', `<div class="tool-intro">A few focused tools for the work around a query. Each uses the schema and SQL already in your workspace.</div><div class="tool-grid">
      <button class="tool-card tool-violet" data-tool="nl"><span class="tool-icon">✳</span><span class="tool-kicker">01 / DRAFT</span><b>Ask in plain English</b><small>Turn a question about your schema into a SQL starting point.</small><i>Open tool ↗</i></button>
      <button class="tool-card tool-cyan" data-tool="index"><span class="tool-icon">⌕</span><span class="tool-kicker">02 / SIMULATE</span><b>Index what-if</b><small>Try an index in a disposable run and compare its plan and timing.</small><i>Open tool ↗</i></button>
      <button class="tool-card tool-coral" data-tool="equivalence"><span class="tool-icon">⇄</span><span class="tool-kicker">03 / PROVE</span><b>Check equivalence</b><small>Compare rows and fingerprints before you adopt a rewrite.</small><i>Open tool ↗</i></button>
      <button class="tool-card tool-amber" data-tool="distribution"><span class="tool-icon">▥</span><span class="tool-kicker">04 / REPEAT</span><b>Timing distribution</b><small>Run repeated samples and inspect median, p95, and spread.</small><i>Open tool ↗</i></button>
      <button class="tool-card tool-blue" data-tool="sensitivity"><span class="tool-icon">↗</span><span class="tool-kicker">05 / COMPARE</span><b>Parameter sensitivity</b><small>Measure how representative inputs change query latency.</small><i>Open analyzer ↗</i></button>
      <button class="tool-card tool-blue" data-tool="dashboard"><span class="tool-icon">◷</span><span class="tool-kicker">06 / MONITOR</span><b>Performance dashboard</b><small>Track query volume, regressions, common smells, and slow queries.</small><i>Open dashboard ↗</i></button>
      <button class="tool-card tool-green" data-tool="saved"><span class="tool-icon">▤</span><span class="tool-kicker">07 / ORGANIZE</span><b>Saved queries</b><small>Keep named SQL and schema drafts in this browser for later.</small><i>Open library ↗</i></button>
    </div>`);
    $$('[data-tool]').forEach(button => button.addEventListener('click', () => showTool(button.dataset.tool)));
  }
  function toolFrame(title, eyebrow, form, note) {
    openModal(title, `<button id="toolsBack" class="back-to-tools">← All tools</button><div class="tool-form-head"><div class="tool-kicker">${esc(eyebrow)}</div><p>${esc(note)}</p></div>${form}<div id="toolOutput"></div>`);
    $('#toolsBack').onclick = showToolbox;
  }
  async function runTool(name) {
    const output = $('#toolOutput'); if (!output) return;
    output.innerHTML = '<div class="tool-running"><i></i> Running against the current workspace…</div>';
    try {
      if (name === 'dashboard') {
        const data = await api('/api/dashboard');
        const smells = Object.entries(data.antipattern_distribution || {}).sort((a,b)=>b[1]-a[1]).slice(0,6);
        const slow = data.top_slow_queries || [];
        output.innerHTML = `<div class="tool-result tool-blue"><div class="tool-result-top"><span>WORKSPACE HEALTH</span><span class="tag">${Number(data.total_queries_analyzed || 0)} QUERIES</span></div><div class="result-summary">${metric('ANALYZED',data.total_queries_analyzed || 0,'Queries benchmarked')}${metric('AVG SPEEDUP',`${Number(data.average_speedup_percent || 0).toFixed(1)}%`,'Across measured runs',true)}${metric('REGRESSIONS',data.total_regressions_detected || 0,'Historical alerts')}</div><div class="result-columns"><div class="result-block">${header('Frequent query smells','TOP FINDINGS')}<div class="block-body">${smells.length ? smells.map(([name,count],i)=>`<div class="dash-row"><span class="dash-rank">0${i+1}</span><span>${esc(name)}</span><b>${count}</b></div>`).join('') : '<div class="summary-text">No patterns recorded yet.</div>'}</div></div><div class="result-block">${header('Slow queries','RECENTLY OBSERVED')}<div class="block-body">${slow.length ? slow.slice(0,5).map((row,i)=>`<div class="dash-query"><span class="dash-rank">0${i+1}</span><span>${esc(row.query_preview || row.query || 'Query')}</span><b>${prettyMs(row.ms ?? row.execution_ms ?? 0)}</b></div>`).join('') : '<div class="summary-text">No slow query records yet.</div>'}</div></div></div><div class="summary-text" style="padding-top:11px">${Number(data.total_indexes_recommended || 0)} index recommendations observed in stored runs.</div></div>`;
      } else if (name === 'sensitivity') {
        let values = [];
        try { values = $('#sensitivityValues').value.trim() ? JSON.parse($('#sensitivityValues').value) : []; } catch (_) { throw new Error('Parameter values must be valid JSON arrays or objects.'); }
        const data = await api('/api/parameter-sensitivity', {ddl_schema:schema.value,query:query.value,parameter_sets:values,strategy:values.length?'manual':'auto',iterations:Number($('#sensitivityIterations').value),workload_profile:$('#workloadProfile').value,scale_multiplier:Number($('#scaleMultiplier').value)});
        const groups = data.groups || [], max = Math.max(...groups.flatMap(g=>g.samples_ms||[g.median_ms]), .01);
        const bars = groups.map((g,i)=>(g.samples_ms||[]).map((sample,j)=>'<div class="sample-bar" style="height:'+Math.max(4,Math.round(sample/max*100))+'%" title="Set '+(i+1)+' run '+(j+1)+' · '+esc(JSON.stringify(g.parameter_values))+': '+Number(sample).toFixed(3)+' ms"></div>').join('')).join('');
        const matrix = groups.map((g,i)=>'<tr><td>'+(i+1)+'</td><td><code>'+esc(JSON.stringify(g.parameter_values))+'</code></td><td class="num">'+g.execution_count+'</td><td class="num">'+prettyMs(g.median_ms)+'</td><td class="num">'+prettyMs(g.p95_ms)+'</td><td class="num">'+prettyMs(g.stddev_ms)+'</td><td class="num">'+g.result_row_count+'</td></tr>').join('');
        const report = JSON.stringify(data,null,2);
        output.innerHTML = '<div class="tool-result tool-blue"><div class="tool-result-top"><span>PARAMETER SENSITIVITY / '+esc(data.status.toUpperCase())+'</span><span class="tag">'+(data.sensitivity_score===null?'INSUFFICIENT DATA':data.sensitivity_score+' / 100')+'</span></div><div class="result-summary">'+metric('SCORE',data.sensitivity_score===null?'—':data.sensitivity_score+'/100','Normalized median spread')+metric('GROUPS',groups.length,'Parameter sets measured')+metric('SPREAD',data.metrics.median_spread_ratio===null?'—':data.metrics.median_spread_ratio+'×','Slowest / fastest median')+'</div><div class="summary-text">'+esc(data.summary)+' '+data.observations.map(esc).join(' ')+'</div><div class="tool-context">VALUES: '+(data.value_source==='synthetic_sandbox'?'synthetic sandbox samples; not production values':'manually supplied')+' · SLOWEST OBSERVED GROUP: '+esc(JSON.stringify(data.slowest_parameter_values))+'</div><div class="distribution-chart" role="img" aria-label="Median latency by parameter set">'+bars+'</div><div class="result-block">'+header('Parameter test matrix',groups.length+' GROUPS')+'<div style="overflow:auto"><table class="data-table"><thead><tr><th>#</th><th>PARAMETERS</th><th class="num">RUNS</th><th class="num">MEDIAN</th><th class="num">P95</th><th class="num">STD DEV</th><th class="num">ROWS</th></tr></thead><tbody>'+matrix+'</tbody></table></div></div><div class="result-block">'+header('Sensitivity observations','OBSERVED CORRELATION')+'<div class="block-body">'+data.observations.map(esc).join('<br>')+'</div></div><button class="run-button" id="exportSensitivity">Export report JSON</button></div>';
        $('#exportSensitivity').onclick=()=>{const blob=new Blob([report],{type:'application/json'});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='queryperf-parameter-sensitivity.json';link.click();URL.revokeObjectURL(link.href);};
      } else if (name === 'nl') {
        const data = await api('/api/nl-to-sql', {prompt:$('#nlPrompt').value,ddl_schema:schema.value,engine:$('#engineSelect').value});
        output.innerHTML = `<div class="tool-result tool-violet"><div class="tool-result-top"><span>GENERATED SQL</span><span class="tag">${data.confidence_score}% confidence</span></div>${codeBlock(data.generated_sql)}<div class="summary-text" style="padding:12px">${esc(data.explanation)}</div><button id="applyToolSql" class="run-button">Use in editor</button></div>`;
        $('#applyToolSql').onclick = () => { query.value=data.generated_sql; closeModal(); setEditor('query'); editorStats(); saveWorkspaceDraft(); toast('Draft SQL loaded. Review it before running.'); };
      } else if (name === 'index') {
        const data = await api('/api/what-if', {ddl_schema:schema.value,query:query.value,index_command:$('#indexCommand').value,engine:$('#engineSelect').value});
        const positive = data.speedup_percent > 0;
        output.innerHTML = `<div class="tool-result tool-cyan"><div class="tool-result-top"><span>INDEX SIMULATION</span><span class="tag ${positive ? 'good' : 'warn'}">${esc(data.verdict)}</span></div><div class="result-summary">${metric('BEFORE',prettyMs(data.before_ms),'Without candidate')}${metric('AFTER',prettyMs(data.after_ms),'With candidate',positive)}${metric('CHANGE',`${Number(data.speedup_percent || 0).toFixed(1)}%`,positive?'improvement':'change',positive)}</div><div class="summary-text">${esc(data.explanation)}</div><div class="result-columns" style="margin-top:12px"><div class="result-block">${header('Before','PLAN')}<div class="plan-tree block-body">${esc(data.plan_before)}</div></div><div class="result-block">${header('After','PLAN')}<div class="plan-tree block-body">${esc(data.plan_after)}</div></div></div></div>`;
      } else if (name === 'equivalence') {
        const data = await api('/api/equivalence-test', {ddl_schema:schema.value,original_query:$('#equivOriginal').value,candidate_query:$('#equivCandidate').value,workload_profile:$('#workloadProfile').value,scale_multiplier:Number($('#scaleMultiplier').value)});
        output.innerHTML = `<div class="tool-result tool-coral"><div class="tool-result-top"><span>RESULT COMPARISON</span><span class="tag ${data.is_equivalent?'good':'bad'}">${esc(data.verdict_badge || data.verdict)}</span></div><div class="result-summary">${metric('SOUNDNESS',`${data.soundness_score} / 100`,'Equivalence score',data.is_equivalent)}${metric('ORIGINAL ROWS',data.row_count_original,'Returned tuples')}${metric('CANDIDATE ROWS',data.row_count_optimized,'Returned tuples')}</div><div class="summary-text">${esc(data.explanation)}</div><div class="checksum-grid"><div><small>ORIGINAL SHA-256</small><code>${esc(data.checksum_original)}</code></div><div><small>CANDIDATE SHA-256</small><code>${esc(data.checksum_optimized)}</code></div></div>${data.differing_rows_sample?.length ? `<div class="notice error-box">Sample differences<br>${data.differing_rows_sample.map(x=>esc(x)).join('<br>')}</div>`:''}</div>`;
      } else {
        const data = await api('/api/benchmark-distribution', {ddl_schema:schema.value,query:query.value,iterations:25});
        const samples = data.samples || [], max = Math.max(...samples, 0.01);
        const bars = samples.map((sample,i) => `<div class="sample-bar" style="height:${Math.max(4,Math.round(sample/max*100))}%" data-index="${i+1}" aria-label="Sample ${i+1}: ${Number(sample).toFixed(3)} ms"></div>`).join('');
        output.innerHTML = `<div class="tool-result tool-amber"><div class="tool-result-top"><span>25 EXECUTION SAMPLES</span><span class="tag">MEDIAN ${prettyMs(data.median_ms)}</span></div><div class="distribution-chart" role="img" aria-label="Execution time across ${data.iterations} samples">${bars}</div><div class="chart-axis"><span>1</span><span>RUN ${data.iterations}</span></div><div class="result-summary">${metric('MIN',prettyMs(data.min_ms),'Fastest sample')}${metric('P95',prettyMs(data.p95_ms),'95th percentile')}${metric('MAX',prettyMs(data.max_ms),'Slowest sample')}</div><div class="summary-text">Median ${prettyMs(data.median_ms)} · Average ${prettyMs(data.avg_ms)}. Repeated measurements vary with host load and database cache state.</div></div>`;
      }
    } catch (error) { output.innerHTML = `<div class="notice error-box">${esc(error.message)}</div>`; }
  }
  function showTool(name) {
    const candidate = current?.optimized_query || query.value;
    if (name === 'sensitivity') {
      toolFrame('Parameter sensitivity','REPRESENTATIVE INPUTS / LATENCY','<label class="tool-label">PARAMETER SETS · OPTIONAL JSON<textarea id="sensitivityValues" class="tool-textarea" placeholder="[ [1], [5], [40] ] or [{\"customer_id\":1},{\"customer_id\":5}]"></textarea></label><div class="tool-context">Leave blank to sample the synthetic sandbox data. These values describe this workload profile only.</div><label class="tool-label">MEASURED RUNS PER SET<select id="sensitivityIterations" class="tool-input"><option value="3">3</option><option value="7" selected>7</option><option value="15">15</option><option value="30">30</option></select></label><button class="run-button" id="runTool">Analyze parameter sensitivity</button>','Repeated measurements run in an isolated SQLite sandbox with the selected workload profile.');
    } else if (name === 'nl') {
      toolFrame('Ask your schema', 'NATURAL LANGUAGE → SQL', `<label class="tool-label">WHAT DO YOU WANT TO FIND?<textarea id="nlPrompt" class="tool-textarea" placeholder="For example: Show each customer's total spend in 2025, highest first"></textarea></label><div class="tool-context">Using the schema in your editor · ${esc($('#engineSelect').value.toUpperCase())}</div><button class="run-button" id="runTool">Draft SQL</button>`, 'The local SQL assistant uses the schema currently in your editor. Treat generated SQL as a draft.');
    } else if (name === 'index') {
      const suggested = current?.index_recommendations?.[0]?.index_command || 'CREATE INDEX idx_orders_customer ON orders(customer_id);';
      toolFrame('Index what-if', 'SANDBOX INDEX SIMULATOR', `<label class="tool-label">INDEX DDL<textarea id="indexCommand" class="tool-textarea short">${esc(suggested)}</textarea></label><div class="tool-context">The candidate index exists only in the disposable simulation.</div><button class="run-button" id="runTool">Simulate index</button>`, 'Measure this index against your current query and see how it changes the execution plan.');
    } else if (name === 'equivalence') {
      toolFrame('Prove query equivalence', 'ROW-BY-ROW SOUNDNESS CHECK', `<label class="tool-label">ORIGINAL QUERY<textarea id="equivOriginal" class="tool-textarea">${esc(query.value)}</textarea></label><label class="tool-label">CANDIDATE QUERY<textarea id="equivCandidate" class="tool-textarea">${esc(candidate)}</textarea></label><button class="run-button" id="runTool">Compare results</button>`, 'Executes both statements in matching sandboxes and compares returned rows and fingerprints.');
    } else if (name === 'saved') {
      showSavedQueries(); return;
    } else if (name === 'dashboard') {
      toolFrame('Performance dashboard', 'HISTORICAL WORKSPACE SIGNALS', '<div class="tool-context">Loading recorded measurements…</div><button class="run-button" id="runTool">Refresh dashboard</button>', 'A read-only summary of query history recorded by this workspace.');
      runTool(name); $('#runTool').onclick = () => runTool(name); return;
    } else {
      toolFrame('Timing distribution', 'REPEATED EXECUTION / 25 SAMPLES', `<div class="tool-context">Current query · ${esc($('#workloadProfile').value)} workload · ${esc($('#scaleMultiplier').value)}× data volume</div><button class="run-button" id="runTool">Run 25 samples</button>`, 'A distribution gives more context than one timing: compare the median and tail with the spread of individual runs.');
    }
    $('#runTool').onclick = () => runTool(name);
  }
  function readSavedQueries() {
    try { return JSON.parse(localStorage.getItem('queryperf.savedQueries') || '[]'); } catch (_) { return []; }
  }
  function showSavedQueries() {
    const drafts = readSavedQueries();
    const list = drafts.length ? drafts.map(draft => `<div class="saved-row"><div class="saved-info"><b>${esc(draft.name)}</b><small>${esc(draft.savedAt)} · ${draft.query.split('\n').length} lines</small><code>${esc(draft.query.slice(0,130))}</code></div><div class="saved-actions"><button data-load-draft="${draft.id}">Load</button><button data-delete-draft="${draft.id}">Delete</button></div></div>`).join('') : '<div class="empty-row">No saved drafts yet. Save the query and schema currently in your editor.</div>';
    toolFrame('Saved queries', 'LOCAL BROWSER LIBRARY', `<div class="saved-form"><label class="tool-label">DRAFT NAME<input id="draftName" class="tool-input" placeholder="e.g. Monthly revenue report" maxlength="64"></label><button id="saveDraft" class="run-button">Save current workspace</button></div><div class="saved-list">${list}</div>`, 'Drafts stay in this browser and include the query, schema, engine, workload profile, and data scale.');
    $('#saveDraft').onclick = () => {
      const name = $('#draftName').value.trim();
      if (!name) { toast('Give this draft a name first.', true); return; }
      const next = readSavedQueries(); next.unshift({id:`${Date.now()}`,name,query:query.value,schema:schema.value,engine:$('#engineSelect').value,workload:$('#workloadProfile').value,scale:$('#scaleMultiplier').value,savedAt:new Date().toLocaleString()});
      localStorage.setItem('queryperf.savedQueries', JSON.stringify(next.slice(0,40))); toast(`Saved “${name}”.`); showSavedQueries();
    };
    $$('[data-load-draft]').forEach(button => button.onclick = () => {
      const draft = readSavedQueries().find(item => item.id === button.dataset.loadDraft); if (!draft) return;
      query.value=draft.query; schema.value=draft.schema; $('#engineSelect').value=draft.engine || 'sqlite'; $('#workloadProfile').value=draft.workload || 'uniform'; $('#scaleMultiplier').value=draft.scale || '1'; setEditor('query'); closeModal(); editorStats(); saveWorkspaceDraft(); toast(`Loaded “${draft.name}”.`);
    });
    $$('[data-delete-draft]').forEach(button => button.onclick = () => { localStorage.setItem('queryperf.savedQueries',JSON.stringify(readSavedQueries().filter(item=>item.id!==button.dataset.deleteDraft))); showSavedQueries(); });
  }
  function showMigrations() {
    if (!current?.migrations?.length) { toast('No index migrations were returned for this analysis.', true); return; }
    const up = current.migrations.map(item=>`-- ${item.name}\n${item.up_sql}`).join('\n\n');
    const down = current.migrations.map(item=>`-- ${item.name}\n${item.down_sql}`).join('\n\n');
    openModal('Index migration scripts', `<div class="tool-intro">Review these generated changes before applying them to a real database. They were derived from this analysis and are not run against your database.</div><div class="result-block" style="margin-top:14px">${header('UP / create indexes',`${current.migrations.length} STATEMENTS`)}${codeBlock(up,String(current.engine || 'SQL').toUpperCase())}</div><div class="result-block">${header('DOWN / rollback', 'REVERSIBLE SCRIPT')}${codeBlock(down,String(current.engine || 'SQL').toUpperCase())}</div><button class="run-button" id="downloadMigrations">Download migration bundle</button>`);
    $('#downloadMigrations').onclick = () => { const blob=new Blob([`-- UP\n${up}\n\n-- DOWN\n${down}\n`],{type:'text/sql'}); const link=document.createElement('a'); link.href=URL.createObjectURL(blob); link.download='queryperf-index-migration.sql'; link.click(); URL.revokeObjectURL(link.href); };
  }
  function openModal(title, body) {
    $('#dialogRoot').innerHTML = `<div class="modal-backdrop" role="dialog" aria-modal="true"><section class="modal"><header class="modal-head"><h2>${esc(title)}</h2><button id="closeModal" aria-label="Close dialog">Close ×</button></header><div class="modal-body">${body}</div></section></div>`;
    $('#closeModal').onclick = closeModal; $('.modal-backdrop').addEventListener('click', e => { if (e.target.classList.contains('modal-backdrop')) closeModal(); });
  }
  function closeModal() { $('#dialogRoot').innerHTML = ''; }
  function exportJson() {
    if (!current) return;
    const blob = new Blob([JSON.stringify(current, null, 2)], {type:'application/json'});
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = `queryperf-${(current.query_fingerprint || 'analysis').slice(0,12)}.json`; link.click(); URL.revokeObjectURL(link.href);
  }
  async function transpile() {
    const from = $('#engineSelect').value;
    openModal('Translate SQL dialect', `<div class="config-row" style="padding:0 0 14px;border:0"><label>FROM<select id="fromEngine"><option value="sqlite">SQLite</option><option value="postgres">PostgreSQL</option><option value="mysql">MySQL</option></select></label><label>TO<select id="toEngine"><option value="postgres">PostgreSQL</option><option value="mysql">MySQL</option><option value="sqlite">SQLite</option></select></label><button class="run-button" id="runTranspile">Translate SQL</button></div><div id="transpileResult" class="result-block"><div class="block-body summary-text">Choose a target engine, then translate the current query.</div></div>`);
    $('#fromEngine').value = from; $('#toEngine').value = from === 'sqlite' ? 'postgres' : 'sqlite';
    $('#runTranspile').onclick = async () => {
      try {
        const data = await api('/api/transpile', {sql:query.value,from_engine:$('#fromEngine').value,to_engine:$('#toEngine').value});
        $('#transpileResult').innerHTML = `${codeBlock(data.transpiled_sql, String(data.target_engine).toUpperCase())}<div class="block-body">${[...(data.dialects_hints || []),...(data.planner_differences || [])].map(n => `<div class="summary-text" style="padding:4px 0">${esc(n)}</div>`).join('')}<button class="run-button" id="applySql" style="margin-top:12px">Use translated SQL</button></div>`;
        $('#applySql').onclick = () => { query.value = data.transpiled_sql; closeModal(); setEditor('query'); editorStats(); saveWorkspaceDraft(); toast('Translated SQL loaded into the editor.'); };
      } catch (error) { toast(error.message, true); }
    };
  }

  $$('[data-editor]').forEach(button => button.addEventListener('click', () => setEditor(button.dataset.editor)));
  $$('.result-tabs button').forEach(button => button.addEventListener('click', () => setView(button.dataset.view)));
  $('#completeBtn').addEventListener('click', showCompletions);
  $('#completionMenu').addEventListener('click', event => {
    const option = event.target.closest('[data-completion-index]');
    if (option) applyCompletion(Number(option.dataset.completionIndex));
  });
  [query,schema].forEach(el => el.addEventListener('input', () => { editorStats(); saveWorkspaceDraft(); }));
  ['engineSelect','workloadProfile','scaleMultiplier'].forEach(id => $(`#${id}`).addEventListener('change', saveWorkspaceDraft));
  $('#analyzeBtn').addEventListener('click', analyze);
  $('#loadSample').addEventListener('click', () => { const item = samples[$('#sampleSelect').value]; schema.value=item.schema; query.value=item.query; editorStats(); saveWorkspaceDraft(); toast('Scenario loaded.'); });
  $$('[data-sample]').forEach(button => button.addEventListener('click', () => { const item=samples[button.dataset.sample]; schema.value=item.schema; query.value=item.query; editorStats(); setEditor('query'); saveWorkspaceDraft(); }));
  $('#clearBtn').addEventListener('click', () => { (activeEditor === 'query' ? query : schema).value=''; editorStats(); saveWorkspaceDraft(); });
  $('#formatBtn').addEventListener('click', () => { const el=activeEditor === 'query' ? query : schema; el.value=el.value.replace(/\s+(FROM|WHERE|JOIN|LEFT JOIN|RIGHT JOIN|INNER JOIN|GROUP BY|ORDER BY|HAVING|LIMIT)\b/gi,'\n$1').replace(/\s+(AND|OR)\s+/gi,'\n  $1 '); editorStats(); saveWorkspaceDraft(); });
  $('#historyOpen').addEventListener('click', showHistory);
  $('#toolboxOpen').addEventListener('click', showToolbox);
  $('#transpileOpen').addEventListener('click', transpile);
  $('#exportJson').addEventListener('click', exportJson);
  $('#exportReport').addEventListener('click', () => window.print());
  document.addEventListener('click', event => { if (event.target.closest('[data-open-migrations]')) showMigrations(); });
  $('#helpOpen').addEventListener('click', () => openModal('Keyboard shortcuts', '<div class="data-table"><div style="padding:10px 0;border-bottom:1px solid var(--line)">Run analysis <span class="tag" style="float:right">⌘ / CTRL + ENTER</span></div><div style="padding:10px 0;border-bottom:1px solid var(--line)">Show SQL schema hints <span class="tag" style="float:right">CTRL + SPACE</span></div><div style="padding:10px 0;border-bottom:1px solid var(--line)">Switch to query <span class="tag" style="float:right">ALT + 1</span></div><div style="padding:10px 0">Switch to schema <span class="tag" style="float:right">ALT + 2</span></div></div>'));
  $('#engineSelect').addEventListener('change', e => { if (e.target.value !== 'sqlite') toast('Analysis is benchmarked in SQLite; selected engine applies to dialect translation.', true); });
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-copy]'); if (!button) return;
    const text = decodeURIComponent(button.dataset.copy); const original = button.textContent;
    try { await navigator.clipboard.writeText(text); } catch (_) { const textarea=document.createElement('textarea'); textarea.value=text; document.body.appendChild(textarea); textarea.select(); document.execCommand('copy'); textarea.remove(); }
    button.style.minWidth = `${button.offsetWidth}px`; button.textContent='Copied'; setTimeout(() => { button.textContent=original; button.style.minWidth=''; },1500);
  });
  document.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') { event.preventDefault(); analyze(); }
    if (event.ctrlKey && event.code === 'Space') { event.preventDefault(); showCompletions(); }
    if (!$('#completionMenu').classList.contains('is-hidden')) {
      if (event.key === 'ArrowDown') { event.preventDefault(); completionSelection = (completionSelection + 1) % completionVisibleItems.length; renderCompletions(); }
      if (event.key === 'ArrowUp') { event.preventDefault(); completionSelection = (completionSelection + completionVisibleItems.length - 1) % completionVisibleItems.length; renderCompletions(); }
      if (event.key === 'Enter' && !event.metaKey && !event.ctrlKey) { event.preventDefault(); applyCompletion(completionSelection); }
      if (event.key === 'Escape') hideCompletions();
    }
    if (event.altKey && event.key === '1') setEditor('query');
    if (event.altKey && event.key === '2') setEditor('schema');
    if (event.key === 'Escape') { hideCompletions(); closeModal(); }
  });
  $('#connectionText').textContent = 'CHECKING SANDBOX';
  api('/api/health').then(() => { $('#connectionText').textContent='SANDBOX ONLINE'; }).catch(() => { $('#connectionText').textContent='SANDBOX OFFLINE'; $('.connection i').style.background='var(--red)'; });
  refreshHistoryCount(); editorStats();
})();
