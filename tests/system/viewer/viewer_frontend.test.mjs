import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../../..');
const STATIC_DIR = path.join(ROOT, 'tools/run_viewer/static');
const modUrl = (name) => pathToFileURL(path.join(STATIC_DIR, name)).href;

/** @brief 创建支持常见 DOM 操作与 Canvas 2D 上下文的轻量模拟节点。 */
function createMockElement(tagName = 'div', id = '') {
  const classes = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const drawStats = { fillRect: 0, strokeRect: 0, fillText: 0 };
  const ctx2d = {
    fillStyle: '', strokeStyle: '', lineWidth: 1, font: '', textAlign: 'left', textBaseline: 'top', globalAlpha: 1,
    save() {}, restore() {}, setTransform() {}, clearRect() {},
    fillRect() { drawStats.fillRect += 1; },
    strokeRect() { drawStats.strokeRect += 1; },
    beginPath() {}, closePath() {}, moveTo() {}, lineTo() {}, arc() {}, rect() {}, clip() {},
    fill() {}, stroke() {},
    fillText() { drawStats.fillText += 1; },
    strokeText() {}, setLineDash() {},
    measureText(text) { return { width: String(text || '').length * 7 }; },
  };
  const el = {
    tagName: tagName.toUpperCase(),
    id,
    innerHTML: '',
    textContent: '',
    value: '',
    checked: false,
    disabled: false,
    hidden: false,
    width: 1200,
    height: 320,
    clientWidth: 1200,
    clientHeight: 320,
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    children: [],
    parentElement: null,
    classList: {
      add(...names) { names.forEach((n) => classes.add(n)); },
      remove(...names) { names.forEach((n) => classes.delete(n)); },
      contains(name) { return classes.has(name); },
      toggle(name, force) {
        if (force === undefined) return classes.has(name) ? (classes.delete(name), false) : (classes.add(name), true);
        if (force) classes.add(name); else classes.delete(name);
        return Boolean(force);
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); if (k === 'id') el.id = String(v); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) { child.parentElement = el; el.children.push(child); return child; },
    append(...nodes) { nodes.forEach((n) => { if (typeof n === 'object' && n) el.appendChild(n); }); },
    replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
    remove() {
      if (el.parentElement) {
        el.parentElement.children = el.parentElement.children.filter((c) => c !== el);
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (listeners.has(type)) listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      const list = listeners.get(evt?.type) || [];
      list.forEach((fn) => fn(evt));
      return true;
    },
    querySelector(sel) {
      if (sel.startsWith('#')) {
        const want = sel.slice(1);
        for (const ch of el.children) {
          if (ch.id === want) return ch;
          const nested = ch.querySelector?.(sel);
          if (nested) return nested;
        }
      }
      return null;
    },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    click() { el.dispatchEvent({ type: 'click', target: el, preventDefault() {} }); },
    getBoundingClientRect() { return { left: 0, top: 0, width: el.clientWidth, height: el.clientHeight, right: 1200, bottom: 320 }; },
    getContext(kind) { return kind === '2d' ? ctx2d : null; },
    _drawStats: drawStats,
  };
  return el;
}

/** @brief 安装浏览器全局模拟环境，供 DOM 依赖模块测试与 app.js 导入使用。 */
function installMockBrowser(fetchImpl) {
  const byId = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  const body = createMockElement('body');
  const documentMock = {
    body,
    documentElement: createMockElement('html'),
    createElement(tag) { return createMockElement(tag); },
    createTextNode(text) { return { nodeType: 3, textContent: String(text) }; },
    getElementById(id) {
      if (id === 'app-shell' && !byId.has(id)) return null;
      if (!byId.has(id)) byId.set(id, createMockElement('div', id));
      return byId.get(id);
    },
    querySelector(sel) {
      if (sel.startsWith('#')) return documentMock.getElementById(sel.slice(1));
      return createMockElement('div');
    },
    querySelectorAll() { return []; },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (docListeners.has(type)) docListeners.set(type, docListeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      (docListeners.get(evt.type) || []).forEach((fn) => fn(evt));
      return true;
    },
  };
  const windowMock = {
    devicePixelRatio: 1,
    innerWidth: 1440,
    innerHeight: 900,
    location: { href: 'http://127.0.0.1:8000/', search: '', hash: '' },
    requestAnimationFrame(cb) { return setTimeout(() => cb(Date.now()), 0); },
    cancelAnimationFrame(id) { clearTimeout(id); },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (winListeners.has(type)) winListeners.set(type, winListeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      (winListeners.get(evt.type) || []).forEach((fn) => fn(evt));
      return true;
    },
  };
  globalThis.document = documentMock;
  globalThis.window = windowMock;
  if (fetchImpl) globalThis.fetch = fetchImpl;
  return { documentMock, windowMock, byId };
}

test('viewport.js handles LOD thresholds, cursor zoom, pan clamping, focusRange and DST ticks', async () => {
  const { TimeViewport, PRESET_SPANS, pickLodMode, computeTimeTicks } = await import(modUrl('viewport.js'));

  assert.equal(pickLodMode(0, 3600), 'micro');
  assert.equal(pickLodMode(0, 21600), 'micro');
  assert.equal(pickLodMode(0, 21601), 'meso');
  assert.equal(pickLodMode(0, 86400), 'meso');
  assert.equal(pickLodMode(0, 7 * 86400), 'meso');
  assert.equal(pickLodMode(0, 7 * 86400 + 1), 'macro');
  assert.ok(PRESET_SPANS);

  const minBound = 1767571200;
  const maxBound = minBound + 30 * 86400;
  const vp = new TimeViewport({ minTime: minBound, maxTime: maxBound, viewStart: minBound, viewEnd: maxBound, widthPx: 1200 });
  const anchorPx = 400;
  const anchorTimeBefore = vp.xToTime(anchorPx);
  vp.zoomAt(anchorPx, 0.25);
  const anchorTimeAfter = vp.xToTime(anchorPx);
  assert.ok(Math.abs(anchorTimeAfter - anchorTimeBefore) < 30, 'cursor anchor time stays stable on zoom');
  assert.ok(vp.viewStart >= minBound && vp.viewEnd <= maxBound);

  // 向左越界平移必须夹紧到 minBound
  vp.panByPx(100000);
  assert.equal(vp.viewStart, minBound);

  // focusRange 聚焦到微观尺度
  vp.focusRange(minBound + 3600, minBound + 5400);
  assert.equal(pickLodMode(vp.viewStart, vp.viewEnd), 'micro');
  const xStart = vp.timeToX(vp.viewStart);
  const xEnd = vp.timeToX(vp.viewEnd);
  assert.ok(Math.abs(xStart) < 1e-6 && Math.abs(xEnd - 1200) < 1e-6);

  // handleKey 键盘左右平移、缩放与全景重置
  vp.applyPreset('day', minBound + 4 * 86400);
  const beforeKeyStart = vp.viewStart;
  assert.equal(vp.handleKey('ArrowRight'), true);
  assert.ok(vp.viewStart > beforeKeyStart);
  assert.equal(vp.handleKey('ArrowLeft', { shiftKey: true }), true);
  const beforeZoomSpan = vp.span;
  assert.equal(vp.handleKey('+'), true);
  assert.ok(vp.span < beforeZoomSpan);
  assert.equal(vp.handleKey('-'), true);
  assert.equal(vp.handleKey('0'), true);
  assert.equal(vp.viewStart, minBound);
  assert.equal(vp.viewEnd, maxBound);
  assert.equal(vp.handleKey('UnmappedKey'), false);

  // 跨夏令时（纽约春季缺 02:00、秋季双 01:00）与上海日常刻度
  const nySpring0 = Date.parse('2026-03-08T00:00:00-05:00') / 1000;
  const nySpring1 = Date.parse('2026-03-09T00:00:00-04:00') / 1000;
  const springTicks = computeTimeTicks(nySpring0, nySpring1, 'America/New_York');
  assert.ok(Array.isArray(springTicks) && springTicks.length >= 2);

  const nyFall0 = Date.parse('2026-11-01T00:00:00-04:00') / 1000;
  const nyFall1 = Date.parse('2026-11-02T00:00:00-05:00') / 1000;
  const fallTicks = computeTimeTicks(nyFall0, nyFall1, 'America/New_York');
  assert.ok(Array.isArray(fallTicks) && fallTicks.length >= 2);

  const shTicks = computeTimeTicks(minBound, minBound + 86400, 'Asia/Shanghai');
  assert.ok(Array.isArray(shTicks) && shTicks.length >= 2);
});

test('tracks.js summarizes multi-agent layouts, hit-tests items, and renders canvas', async () => {
  const { TimeViewport } = await import(modUrl('viewport.js'));
  const { TimelineCanvasRenderer, hitTestTrack, summarizeTrackLayout } = await import(modUrl('tracks.js'));

  const t0 = 1767571200;
  const vp = new TimeViewport({ minTime: t0, maxTime: t0 + 3600, viewStart: t0, viewEnd: t0 + 3600, widthPx: 1200 });
  const timelineData = {
    lod: 'micro',
    start: t0,
    end: t0 + 3600,
    minimap: { buckets: [{ t0, t1: t0 + 3600, tokens: 1200, anomalies: 1, failed: 0 }] },
    tracks: [
      {
        agent_id: 1, name: '林晚', color: '#58a6ff',
        stays: [{ session_id: 's1', city_id: 'c1', location_id: 'home', display_name: '家',
          entry_kind: 'run_start', entered_at: t0, left_at: t0 + 3600,
          weather: { condition: '晴', speed_factor: 1.0 } }],
        activities_main: [{ activity_id: 'm1', kind: 'sleep', started_at: t0, ended_at: t0 + 1800,
          status: 'completed', label: '睡觉', continuous_group_id: null, continuous_mark: '—', segments: [] }],
        activities_side: [{ activity_id: 'side1', kind: 'interact', started_at: t0 + 1800, ended_at: t0 + 2400,
          status: 'completed', label: '使用哔哩哔哩《测试》', continuous_group_id: 'cu-1',
          continuous_mark: '01/05 08:30–08:40 · 第 1 段，共 2 段',
          segments: [{ start_ts: t0 + 1800, end_ts: t0 + 2400, progress_seq: 5, content_id: 'c1', content_title: '测试' }] }],
        phone_events: [{ event_seq: 6, occurred_at: t0 + 2500, kind: 'app_foreground', app_id: 'amap',
          step: 'navigation', title: '导航', label: 'app 前台 · 高德地图 · 导航' }],
        macro_buckets: [],
        wakeups: [{ wakeup_id: 'w1', occurred_at: t0 + 1800, kind: 'rejected', rejected_count: 1,
          retry_count: 0, has_compaction: false, sub_session_kind: null }],
      },
      {
        agent_id: 2, name: '陈曦', color: '#3fb950',
        stays: [], activities_main: [], activities_side: [], phone_events: [], macro_buckets: [], wakeups: [],
      },
    ],
  };
  const seriesData = {
    thresholds: { maximum_energy_kcal: 2400, hunger_threshold_kcal: 800, emergency_threshold_kcal: 400 },
    agents: [
      { agent_id: 1, name: '林晚', color: '#58a6ff', mode: 'raw',
        points: [{ t: t0, energy_kcal: 1900, sleep_deficit_hours: 0.2, relaxation_need: 0.1, social_need: 0.1, balance_fen: 10000 }],
        palate_markers: [{ seq: 7, t: t0 + 2000, source_kind: 'goods_received', name: '牛肉面',
          store_name: '一心面馆', quality: '好', palate_verdict: 'familiar', applied_delta: 0.1 }] },
    ],
  };

  const collapsed = new Set([2]);
  const layout = summarizeTrackLayout(timelineData, seriesData, vp, collapsed);
  assert.ok(layout);
  const items = Array.isArray(layout) ? layout : (layout.items || []);
  assert.ok(items.length > 0);
  const targetItem = items.find((item) => item.x !== undefined && item.y !== undefined && (item.w > 0 || item.width > 0));
  if (targetItem) {
    const hit = hitTestTrack(items, targetItem.x + 1, targetItem.y + 1);
    assert.ok(hit !== null);
  }
  assert.equal(hitTestTrack(items, -9999, -9999), null);

  const { windowMock } = installMockBrowser();
  const minimapCanvas = createMockElement('canvas', 'minimap-canvas');
  const timelineCanvas = createMockElement('canvas', 'timeline-canvas');
  const renderer = new TimelineCanvasRenderer({ minimapCanvas, timelineCanvas, viewport: vp });
  renderer.setCollapsedAgents(collapsed);
  renderer.setData({ timelineData, seriesData });
  assert.ok(renderer.layout && renderer.layout.groups.length === 2);
  assert.equal(renderer.layout.groups[1].collapsed, true);
  const palateItem = renderer.layout.items.find((it) => it.kind === 'palate');
  assert.ok(palateItem && palateItem.tooltip.includes('牛肉面'));
  assert.ok(minimapCanvas._drawStats.fillRect > 0 && minimapCanvas._drawStats.strokeRect > 0);
  assert.ok(timelineCanvas._drawStats.fillRect > 0 && timelineCanvas._drawStats.fillText > 0);

  // Minimap 拖拽刷选在画布外释放 mouseup 仍应提交视口范围。
  minimapCanvas.dispatchEvent({ type: 'mousedown', button: 0, clientX: 120 });
  windowMock.dispatchEvent({ type: 'mousemove', clientX: 600 });
  windowMock.dispatchEvent({ type: 'mouseup', clientX: 600 });
  assert.ok(vp.viewStart > t0 && vp.viewEnd < t0 + 3600);
  renderer.destroy();
});

test('drawer.js builds tabs, formats gate pills and renders inspector drawer', async () => {
  const { InspectorDrawer, buildDrawerTabs, formatGatePills } = await import(modUrl('drawer.js'));

  const pills = formatGatePills({
    main_slot_busy: true, side_slot_busy: false, sleeping: false, in_transit: true, pending_conclusions: ['act-1'],
  });
  assert.ok(Array.isArray(pills) && pills.length >= 4);

  const payload = {
    wakeup: {
      wakeup_id: 'w-1', agent_id: 1, agent_name: '林晚', local_date: '2026-01-05', occurred_at: 1767571200,
      wake_reasons: ['session_open'], reminded_errands: ['买纸巾'],
      prev_wakeup_id: null, next_wakeup_id: 'w-2', prev_anomaly_wakeup_id: null, next_anomaly_wakeup_id: 'w-2',
    },
    situation: {
      location_name: '家', session_kind: 'stay', weather: '晴', balance_fen: 12000,
      body_levels: { appetite: '不饿' }, body_values: { energy_kcal: 1900 },
      gate: { main_slot_busy: false, side_slot_busy: false, sleeping: false, in_transit: false, pending_conclusions: [] },
      active_activities: [], paused_activities: [], errands: [], orders: [], day_plan: null,
    },
    compaction: { compacted: false, compacted_through_seq: null, before_tokens: null, after_tokens: null,
      folded_groups: null, kept_tail_groups: null, fold_summary: null },
    incoming_boundary: [{ tool_call_id: 'tc-0', boundary: {}, changes: { 进度层: { added: ['x'] } }, result: {} }],
    turns: [{
      turn_index: 1, req_seq: 10, resp_seq: 11, call_class: 'turn_with_history', model: 'test-model', usage: {},
      reasoning_content: '思考轨迹原文', assistant_content: '',
      tool_calls: [{ id: 'tc-1', name: 'start_side_activity', arguments: {}, tool_response: {},
        action_outcome: { status: 'rejected', error_code: 'ACTION_REQUEST_INVALID', reason: '不可用',
          fix: '先搜索', self_note: '测试自述' } }],
      sub_sessions: [{
        kind: 'search_session', activity_id: 's-1', app_name: '美团', query_or_prompt: '牛肉面',
        thread_turn: 1, new_chat: true,
        turns: [{ turn_index: 1, req_seq: 12, resp_seq: 13, reasoning_content: '搜面', tool_calls: [] }],
        fact_guard_result: { summary_or_reply: '一心面馆', goods_rows: [{ name: '牛肉面' }], place_rows: [], state: 'finished' },
      }],
    }],
    full_audit: null,
  };
  const tabs = buildDrawerTabs(payload);
  assert.ok(tabs);

  installMockBrowser();
  const container = createMockElement('aside');
  let includeFullToggled = null;
  const drawer = new InspectorDrawer(container, {
    onNavigateWakeup() {},
    onRequestFullAudit() {},
    onToggleIncludeFull(flag) { includeFullToggled = flag; },
  });
  assert.doesNotThrow(() => drawer.setWakeup(payload));
  assert.ok(container.innerHTML.length > 0 || container.children.length > 0);
  assert.match(container.innerHTML, /toggle-include-full/);

  container.dispatchEvent({
    type: 'change',
    target: { dataset: { action: 'toggle-include-full' }, checked: true },
  });
  assert.equal(includeFullToggled, true);

  // drill_items 必须按 block_key 精准过滤，不串块泄露。
  drawer.setWakeup({
    ...payload,
    full_audit: [{
      turn_index: 1, req_seq: 10, stage: 'action', stage_label: '选择动作',
      message_chars: 100, tool_chars: 50, warnings: [],
      blocks: [
        { id: 'message:0:system', key: 'system', label: '系统层', text: 'sys', chars: 3 },
        { id: 'message:1:tool', key: 'tool', label: '工具层', text: 'tool', chars: 4 },
        { id: 'message:1:progress', key: 'progress', label: '进度层', text: 'prog', chars: 4 },
      ],
      drill_items: [
        { block_key: 'tool', label: '工具层门禁 · gate', text: '{}' },
        { block_key: 'progress', label: '08:00 · action_result', text: '{}' },
      ],
      diff: [], raw_request: {}, raw_response: {},
    }],
  });
  assert.doesNotMatch(container.innerHTML, /工具层门禁 · gate/);
  container.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'select-block', blockId: 'message:1:tool' } }) },
  });
  assert.match(container.innerHTML, /工具层门禁 · gate/);
  assert.doesNotMatch(container.innerHTML, /08:00 · action_result/);
});

test('api.js handles AbortController debouncing and English error responses', async () => {
  const seen = [];
  let eventsCalls = 0;
  let firstAborted = false;
  const { documentMock } = installMockBrowser(async (url, opts = {}) => {
    seen.push({ url: String(url), method: opts.method || 'GET', signal: opts.signal, body: opts.body });
    if (String(url).includes('/api/events')) {
      eventsCalls += 1;
      if (eventsCalls === 1) {
        return new Promise((_, reject) => {
          opts.signal?.addEventListener('abort', () => {
            firstAborted = true;
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          });
        });
      }
    }
    if (String(url).includes('/api/sql')) {
      const errBody = { error: 'Write statements are forbidden', code: 'FORBIDDEN' };
      return {
        ok: false, status: 403,
        async text() { return JSON.stringify(errBody); },
        async json() { return errBody; },
      };
    }
    return {
      ok: true, status: 200,
      async json() { return { ok: true, url: String(url) }; },
    };
  });
  assert.ok(documentMock);

  const api = await import(modUrl('api.js'));
  const meta = await api.fetchMeta({ sync: true });
  assert.equal(meta.ok, true);
  assert.ok(seen.some((r) => r.url.includes('/api/meta') && r.url.includes('sync=1')));

  // 连续发起 fetchEvents 时，前一次请求应被 AbortController 中止。
  const p1 = api.fetchEvents({ start: 1, end: 100 }).catch((err) => err);
  const p2 = api.fetchEvents({ start: 2, end: 200 });
  const [r1, r2] = await Promise.all([p1, p2]);
  assert.equal(r2.ok, true);
  assert.ok(firstAborted && (r1?.code === 'ABORTED' || r1?.name === 'AbortError'));

  await assert.rejects(() => api.postSql({ sql: 'DELETE FROM event_index', target: 'index' }), /Write statements are forbidden/);
});

test('views.js renders DiagnosticsView and EventsSqlView with wakeup/event penetration', async () => {
  installMockBrowser();
  const { DiagnosticsView, EventsSqlView } = await import(modUrl('views.js'));

  const diagEl = createMockElement('section');
  const eventsEl = createMockElement('section');
  const penetrated = [];
  const diag = new DiagnosticsView(diagEl, {
    onOpenEvent: (seq) => penetrated.push(['event', seq]),
    onOpenWakeup: (wid) => penetrated.push(['wakeup', wid]),
    onOpenEventId: (eid) => penetrated.push(['event-id', eid]),
  });
  const eventsSql = new EventsSqlView(eventsEl, {
    onOpenEvent: (seq) => penetrated.push(['event', seq]),
    onOpenWakeup: (wid) => penetrated.push(['wakeup', wid]),
    onRunSql: ({ sql, target }) => {
      penetrated.push(['sql', sql, target]);
      eventsSql.setSqlResult({ columns: ['event_seq'], rows: [[1]], row_count: 1, truncated: false, elapsed_ms: 0.5, target });
    },
  });

  assert.doesNotThrow(() => diag.setData({
    overview: {
      summary: { event_count: 10, wakeup_count: 2, compaction_count: 0, action_requested: 2,
        action_accepted: 1, action_rejected: 1, accept_rate: 0.5, total_spent_fen: 1200,
        current_balances: [{ agent_id: 1, name: '林晚', balance_fen: 8800 }] },
      daily_model_usage: [{ local_date: '2026-01-05', by_class: {}, prompt_tokens: 500, cached_tokens: 300,
        uncached_tokens: 200, completion_tokens: 40, cache_hit_ratio: 0.6, compaction_count: 0, truncation_retry_count: 0 }],
      rejection_leaderboard: [{ error_code: 'ACTION_REQUEST_INVALID', count: 1, latest_seq: 4,
        latest_wakeup_id: 'w-1', sample_reason: 'invalid', agent_ids: [1] }],
      activity_breakdown: [{ kind: 'interact', label: '互动', count: 1, total_seconds: 600 }],
    },
    memories: {
      digests: { year: [], month: [], day: [{ period: '2026-01-05', digests: {
        food: { text: '吃了牛肉面', source_event_ids: ['e-1'], cited_event_ids: ['e-1'] },
        work: null, life: null }, fallback: [] }] },
      day_plans: [], errands: [], episodes: [],
      memory_md: [{ agent_id: 1, name: '林晚', content: '# 林晚\n测试记忆' }],
    },
    commerce: {
      ledger: [{ event_seq: 2, occurred_at: 1767571200, account: 'agent:1', delta_fen: -1200,
        balance_after_fen: 8800, kind: 'purchase_payment', detail_text: '牛肉面' }],
      orders: [], diet_palate: [],
    },
  }));
  assert.ok(diagEl.innerHTML.length > 0 || diagEl.children.length > 0);
  assert.match(diagEl.innerHTML, /林晚 \(#1\) MEMORY\.md/);
  assert.match(diagEl.innerHTML, /# 林晚/);
  assert.doesNotMatch(diagEl.innerHTML, /\[object Object\]/);

  diagEl.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'open-wakeup', wakeupId: 'w-1' } }) },
  });
  diagEl.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'search-event-id', val: 'e-1' } }) },
  });
  diagEl.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'open-seq', val: '2' } }) },
  });

  assert.doesNotThrow(() => eventsSql.setEventsPage({
    items: [{ event_seq: 1, occurred_at: 1767571200, agent_id: 1, agent_name: '林晚',
      event_type: 'decision_started', wakeup_id: 'w-1', activity_id: null, summary_text: '唤醒', error_flag: null }],
    total: 1,
    next_cursor: null,
  }));
  assert.ok(eventsEl.innerHTML.length > 0 || eventsEl.children.length > 0);
  eventsEl.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'open-event-row', seq: '1', wakeupId: 'w-1' } }) },
  });
  eventsEl.dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { action: 'run-sql' } }) },
  });
  assert.deepEqual(penetrated, [
    ['wakeup', 'w-1'],
    ['event-id', 'e-1'],
    ['event', 2],
    ['event', 1],
    ['sql', eventsSql.sqlText, 'index'],
  ]);
});

test('app.js loads cleanly in Node and implements serial 2500ms live sync and jump controls', async () => {
  const metaPayloads = [
    {
      run_id: 'live-run', source_kind: 'run', source_path: 'live-run', timezone: 'Asia/Shanghai',
      window: { start: 1767571200, end: 1767657600 },
      data_range: { first_at: 1767571200, last_at: 1767574800 },
      indexed_through_seq: 10, total_events: 10, experiment_completed: false,
      agents: [{ agent_id: 1, name: '林晚', color: '#58a6ff' }],
      lineage: [{ run_id: 'parent-run', checkpoint_id: 'cp-1', end_reason: 'interrupted', discarded_events: 2, branched_at: '2026-01-05T00:00:00Z' }],
      liveness: { liveness: 'waiting_for_model', runtime: { status: 'running' }, heartbeat: { age_seconds: 1 } },
      catalog: { missing_assets: [], ready: true },
      input_warnings: { status: 'ok', items: [] },
      event_type_counts: { decision_started: 1 },
    },
  ];
  const requestedUrls = [];
  const { documentMock, windowMock, byId } = installMockBrowser(async (url) => {
    const target = String(url);
    requestedUrls.push(target);
    if (target.includes('/api/meta')) {
      return { ok: true, status: 200, async json() { return metaPayloads[0]; } };
    }
    if (target.includes('/api/event/')) {
      return { ok: true, status: 200, async json() { return { event: { event_seq: 12 }, wakeup_id: null }; } };
    }
    if (target.includes('/api/wakeup/')) {
      return {
        ok: true, status: 200,
        async json() {
          return {
            wakeup: { wakeup_id: decodeURIComponent(target.split('/api/wakeup/')[1].split('?')[0]), agent_id: 1 },
            situation: {}, compaction: {}, incoming_boundary: [], turns: [], full_audit: null,
          };
        },
      };
    }
    return {
      ok: true, status: 200,
      async json() {
        return { lod: 'meso', start: 1767571200, end: 1767657600, tracks: [], agents: [], items: [], total: 0,
          summary: { current_balances: [] }, daily_model_usage: [], rejection_leaderboard: [], activity_breakdown: [],
          digests: { year: [], month: [], day: [] }, day_plans: [], errands: [], episodes: [], memory_md: [],
          ledger: [], orders: [], diet_palate: [] };
      },
    };
  });
  assert.ok(documentMock && windowMock);

  const appSource = readFileSync(path.join(STATIC_DIR, 'app.js'), 'utf8');
  assert.match(appSource, /2500/);
  assert.match(appSource, /waiting_for_model/);
  assert.match(appSource, /fetchMeta/);

  const appMod = await import(modUrl('app.js'));
  assert.deepEqual(appMod.parseJumpTarget('#42'), { kind: 'seq', seq: 42 });
  assert.deepEqual(appMod.parseJumpTarget('wakeup-1'), { kind: 'wakeup', wakeupId: 'wakeup-1' });
  assert.deepEqual(
    appMod.parseJumpTarget('run-1:wake:1767571200:v5:a1'),
    { kind: 'wakeup', wakeupId: 'run-1:wake:1767571200:v5:a1' },
  );
  assert.deepEqual(appMod.parseJumpTarget('牛肉面'), { kind: 'query', q: '牛肉面' });

  assert.equal(appMod.isLiveCapable({ source_kind: 'run', liveness: { liveness: 'running' } }), true);
  assert.equal(appMod.isLiveCapable({ source_kind: 'run', liveness: { liveness: 'waiting_for_model' } }), true);
  assert.equal(appMod.isLiveCapable({ source_kind: 'run', liveness: { liveness: 'stopped' } }), false);
  assert.equal(appMod.isLiveCapable({ source_kind: 'export', liveness: null }), false);

  const lineageHtml = appMod.buildLineageHtml(metaPayloads[0]);
  assert.match(lineageHtml, /parent-run/);
  assert.match(lineageHtml, /cp-1/);

  // 2500ms 串行防重入守卫：前次请求未返回时第二次 tick 绝不重入。
  let releaseSlow;
  const syncCalls = [];
  const syncCtrl = appMod.createSyncController({
    fetchMetaFn: (opts) => {
      syncCalls.push(opts);
      return new Promise((resolve) => { releaseSlow = () => resolve({ indexed_through_seq: 11 }); });
    },
  });
  const firstTick = syncCtrl.tick(true);
  assert.equal(syncCtrl.isInFlight(), true);
  const concurrentResult = await syncCtrl.tick(true);
  assert.equal(concurrentResult, null);
  assert.equal(syncCalls.length, 1);
  releaseSlow();
  await firstTick;
  assert.equal(syncCtrl.isInFlight(), false);

  const app = await appMod.initApp(documentMock);
  assert.ok(app && typeof app.destroy === 'function');
  assert.equal(byId.get('toggle-live-sync').checked, true);

  // 实时推进后若停留在右边缘，视口上限应自动向右延展。
  app.applyMeta({
    ...metaPayloads[0],
    indexed_through_seq: 15,
    total_events: 15,
    data_range: { first_at: 1767571200, last_at: 1767578400 },
  });
  assert.equal(app.viewport.maxTime, 1767578400);
  assert.equal(app.viewport.viewEnd, 1767578400);

  // #seq 与 WorldMock :wake: 格式跳转直达抽屉。
  await app.handleJump('#12');
  assert.ok(requestedUrls.some((u) => u.includes('/api/event/12')));
  await app.handleJump('live-run:wake:1767571200:v5:a1');
  assert.ok(requestedUrls.some((u) => u.includes('/api/wakeup/live-run%3Awake%3A1767571200%3Av5%3Aa1')));

  // Ctrl/Meta/Alt 组合键不得触发视口快捷键拦截。
  let prevented = false;
  const beforeCtrl = app.viewport.viewStart;
  documentMock.dispatchEvent({
    type: 'keydown', key: 'a', ctrlKey: true, target: { tagName: 'DIV' },
    preventDefault() { prevented = true; },
  });
  assert.equal(prevented, false);
  assert.equal(app.viewport.viewStart, beforeCtrl);

  app.destroy();
});

test('app.js supports unloaded welcome screen, pywebview pick_folder, and folder drag-and-drop', async () => {
  const unloadedMeta = {
    loaded: false,
    run_id: null,
    source_kind: null,
    recent_runs: [
      { path: 'D:/runs/alpha', name: 'alpha', run_id: 'alpha-run', source_kind: 'run' },
    ],
  };
  const loadedAlpha = {
    loaded: true,
    run_id: 'alpha-run', source_kind: 'run', source_path: 'D:/runs/alpha', timezone: 'Asia/Shanghai',
    window: { start: 1767571200, end: 1767657600 },
    data_range: { first_at: 1767571200, last_at: 1767574800 },
    indexed_through_seq: 5, total_events: 5, experiment_completed: false,
    agents: [{ agent_id: 1, name: '林晚', color: '#58a6ff' }],
    lineage: [], liveness: { liveness: 'stopped' },
    catalog: { missing_assets: [], ready: true }, input_warnings: { status: 'ok', items: [] },
    event_type_counts: {},
  };
  const loadedBeta = { ...loadedAlpha, run_id: 'beta-run', source_path: 'D:/runs/beta' };

  const postedOpens = [];
  const { documentMock, windowMock, byId } = installMockBrowser(async (url, init) => {
    const target = String(url);
    if (target.includes('/api/meta')) return { ok: true, status: 200, async json() { return unloadedMeta; } };
    if (target.includes('/api/open-source')) {
      const body = JSON.parse(init.body);
      postedOpens.push(body.path);
      return { ok: true, status: 200, async json() { return loadedAlpha; } };
    }
    return {
      ok: true, status: 200,
      async json() {
        return { lod: 'meso', start: 1767571200, end: 1767657600, tracks: [], agents: [], items: [], total: 0,
          summary: { current_balances: [] }, daily_model_usage: [], rejection_leaderboard: [], activity_breakdown: [],
          digests: { year: [], month: [], day: [] }, day_plans: [], errands: [], episodes: [], memory_md: [],
          ledger: [], orders: [], diet_palate: [] };
      },
    };
  });

  const additionalMessages = [];
  windowMock.chrome = {
    webview: {
      postMessageWithAdditionalObjects(tag, list) {
        additionalMessages.push([tag, list]);
      },
    },
  };
  windowMock.pywebview = {
    api: {
      async pick_folder() { return { ok: true, cancelled: false, meta: loadedBeta }; },
      async consume_dropped_probe() { return { ok: true, meta: loadedBeta }; },
    },
  };

  const appMod = await import(modUrl('app.js'));
  const app = await appMod.initApp(documentMock);
  assert.equal(byId.get('workspace').classList.contains('hidden'), true);
  assert.equal(byId.get('welcome-screen').classList.contains('hidden'), false);
  assert.match(byId.get('welcome-recent-list').innerHTML, /alpha-run/);

  // 点击近期运行卡片发起 /api/open-source 并进入主工作台。
  byId.get('welcome-recent-list').dispatchEvent({
    type: 'click',
    target: { closest: () => ({ dataset: { sourcePath: 'D:/runs/alpha' } }) },
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(postedOpens, ['D:/runs/alpha']);
  assert.equal(app.state.meta.run_id, 'alpha-run');
  assert.equal(byId.get('welcome-screen').classList.contains('hidden'), true);

  // 点击选择文件夹调用桌面原生 pick_folder。
  await byId.get('btn-open-source').click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(app.state.meta.run_id, 'beta-run');

  // 拖放目录触发 dropOverlay，经 webkitGetAsEntry 回传 manifest.json 探测文件到桌面桥接。
  documentMock.dispatchEvent({ type: 'dragenter', dataTransfer: { types: ['Files'] }, preventDefault() {} });
  assert.equal(byId.get('drop-overlay').classList.contains('hidden'), false);
  const fakeManifest = { name: 'manifest.json' };
  documentMock.dispatchEvent({
    type: 'drop',
    preventDefault() {},
    dataTransfer: {
      types: ['Files'],
      items: [{
        webkitGetAsEntry: () => ({
          isDirectory: true,
          name: 'dropped-run',
          getFile(name, _opts, okCb) {
            assert.equal(name, 'manifest.json');
            okCb({ file(cb) { cb(fakeManifest); } });
          },
        }),
      }],
    },
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(byId.get('drop-overlay').classList.contains('hidden'), true);
  assert.equal(additionalMessages.length, 1);
  assert.equal(additionalMessages[0][0], 'FilesDropped');

  app.destroy();
  assert.equal(windowMock.__worldmockOnDesktopDrop, undefined);
});
