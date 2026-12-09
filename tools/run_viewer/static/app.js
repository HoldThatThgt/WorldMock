/** @brief 运行查看器前端入口：顶栏定位、实时串行同步控制器、快捷键与三面板协同联动。 */

import * as api from './api.js';
import { InspectorDrawer, escapeHtml } from './drawer.js';
import { ActivityStreamView } from './stream.js';
import { DEFAULT_LABEL_WIDTH, TimelineCanvasRenderer } from './tracks.js';
import { PRESET_SPANS, TimeViewport, pickLodMode } from './viewport.js';
import { DiagnosticsView, EventsSqlView } from './views.js';

export const SYNC_INTERVAL_MS = 2500;

/** @brief 判断当前数据源是否处于可实时盯盘的运行状态。 */
export function isLiveCapable(meta) {
  const status = meta?.liveness?.liveness;
  return meta?.source_kind === 'run' && (status === 'running' || status === 'waiting_for_model');
}

/** @brief 解析全局直达输入：#序号 / wakeup_id / 关键词。 */
export function parseJumpTarget(raw) {
  const text = String(raw || '').trim();
  if (!text) return null;
  const seqMatch = text.match(/^#?(\d+)$/);
  if (seqMatch) {
    return { kind: 'seq', seq: Number(seqMatch[1]) };
  }
  if (/^(wk|wakeup)[-_]/i.test(text) || /:wake:/i.test(text)) {
    return { kind: 'wakeup', wakeupId: text };
  }
  return { kind: 'query', q: text };
}

/** @brief 构造运行身份、分支谱系、目录缺失与运行输入警告弹框内容。 */
export function buildLineageHtml(meta) {
  if (!meta) return '<div class="empty-state">暂无元信息</div>';
  const lineage = Array.isArray(meta.lineage) ? meta.lineage : [];
  const lineageRows = lineage.length
    ? lineage
        .map(
          (item) => `<tr>
            <td class="mono-meta">${escapeHtml(item.run_id)}</td>
            <td class="mono-meta">${escapeHtml(item.checkpoint_id || '—')}</td>
            <td>${escapeHtml(item.end_reason || '—')}</td>
            <td class="mono-meta">${escapeHtml(item.discarded_events ?? 0)}</td>
            <td class="mono-meta">${escapeHtml(item.branched_at || '—')}</td>
          </tr>`,
        )
        .join('')
    : '<tr><td colspan="5" class="empty-state">无上游分支谱系</td></tr>';

  const missingAssets = meta.catalog?.missing_assets || [];
  const warnings = meta.input_warnings?.items || [];
  const counts = Object.entries(meta.event_type_counts || {})
    .map(([k, v]) => `<span class="badge badge-muted">${escapeHtml(k)}: ${escapeHtml(v)}</span>`)
    .join(' ');

  return `
    <div class="kv-grid" style="margin-bottom:12px;">
      <div class="kv-item"><div class="kv-label">运行身份</div><div class="kv-value">${escapeHtml(meta.run_id)}</div></div>
      <div class="kv-item"><div class="kv-label">源类型</div><div class="kv-value">${escapeHtml(meta.source_kind)}</div></div>
      <div class="kv-item"><div class="kv-label">时区</div><div class="kv-value">${escapeHtml(meta.timezone)}</div></div>
      <div class="kv-item"><div class="kv-label">完成状态</div><div class="kv-value">${meta.experiment_completed ? '已完结' : '未完结'}</div></div>
    </div>
    <div class="mono-meta" style="margin-bottom:10px;">路径：${escapeHtml(meta.source_path || '—')}</div>
    ${missingAssets.length ? `<div class="error-banner" style="margin-bottom:8px;">缺失冻结目录：${escapeHtml(missingAssets.join(', '))}</div>` : ''}
    ${warnings.length ? `<div class="error-banner" style="margin-bottom:8px;">输入警告 (${escapeHtml(meta.input_warnings?.status)}): ${escapeHtml(JSON.stringify(warnings))}</div>` : ''}
    <h4 style="margin:8px 0 4px;">分支谱系 (lineage)</h4>
    <table class="data-table">
      <thead><tr><th>父运行</th><th>检查点</th><th>结束原因</th><th>丢弃事件</th><th>分支时刻</th></tr></thead>
      <tbody>${lineageRows}</tbody>
    </table>
    <h4 style="margin:10px 0 4px;">事件类型计数</h4>
    <div style="display:flex;flex-wrap:wrap;gap:4px;">${counts || '<span class="mono-meta">无</span>'}</div>
  `;
}

/** @brief 创建 2500 ms 串行防重入实时同步控制器。 */
export function createSyncController({
  fetchMetaFn = api.fetchMeta,
  onMeta = () => {},
  onError = () => {},
  intervalMs = SYNC_INTERVAL_MS,
  setIntervalFn = (...args) => globalThis.setInterval(...args),
  clearIntervalFn = (id) => globalThis.clearInterval(id),
} = {}) {
  let timerId = null;
  let enabled = false;
  let inFlight = false;

  async function tick(forceSync = true) {
    if (inFlight) return null;
    inFlight = true;
    try {
      const meta = await fetchMetaFn({ sync: forceSync });
      onMeta(meta);
      return meta;
    } catch (err) {
      if (err?.code !== 'ABORTED') onError(err);
      return null;
    } finally {
      inFlight = false;
    }
  }

  function start() {
    if (timerId !== null) return;
    enabled = true;
    timerId = setIntervalFn(() => {
      if (enabled) tick(true);
    }, intervalMs);
  }

  function stop() {
    enabled = false;
    if (timerId !== null) {
      clearIntervalFn(timerId);
      timerId = null;
    }
  }

  function setEnabled(next) {
    if (next) start();
    else stop();
  }

  return {
    start,
    stop,
    tick,
    setEnabled,
    isRunning: () => enabled && timerId !== null,
    isInFlight: () => inFlight,
  };
}

const rangeFormatters = new Map();

function formatRangeText(start, end, timezone) {
  try {
    const tz = timezone || 'UTC';
    let fmt = rangeFormatters.get(tz);
    if (!fmt) {
      fmt = new Intl.DateTimeFormat('zh-CN', {
        timeZone: tz,
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
      });
      rangeFormatters.set(tz, fmt);
    }
    return `${fmt.format(new Date(start * 1000))} – ${fmt.format(new Date(end * 1000))}`;
  } catch {
    return `${start} – ${end}`;
  }
}

/** @brief 计算保持同档 LOD 不越界的 ±50% 视口预取窗口，减少平移白边与频繁请求。 */
export function computeOverscanWindow(viewport) {
  const vs = Math.floor(Number(viewport.viewStart));
  const ve = Math.ceil(Number(viewport.viewEnd));
  const span = Math.max(1, ve - vs);
  const lod = pickLodMode(vs, ve);
  const maxSpan = lod === 'micro' ? 21600 : lod === 'meso' ? 7 * 86400 : Math.max(span, viewport.maxTime - viewport.minTime);
  const extraEachSide = Math.max(0, Math.floor(Math.min(span * 0.5, (maxSpan - span) / 2)));
  const start = Math.max(Math.floor(viewport.minTime), vs - extraEachSide);
  const end = Math.min(Math.ceil(viewport.maxTime), ve + extraEachSide);
  return { start, end: Math.max(start + 1, end), lod };
}

/** @brief 构造近期可打开运行列表按钮 HTML。 */
export function buildRecentRunsHtml(items) {
  const runs = Array.isArray(items) ? items : [];
  if (!runs.length) return '<div class="empty-state">暂未在 .work/runs 下发现可打开运行。</div>';
  return runs
    .map(
      (item) => `<button type="button" class="recent-run-item" data-source-path="${escapeHtml(item.path)}">
        <span>
          <span class="recent-run-main">${escapeHtml(item.run_id || item.name)}</span>
          <span class="mono-meta" style="margin-left:8px;">${escapeHtml(item.path)}</span>
        </span>
        <span class="badge badge-muted">${escapeHtml(item.source_kind)}</span>
      </button>`,
    )
    .join('');
}

function isUnloadedMeta(meta) {
  return !meta || meta.loaded === false || !meta.run_id;
}

/** @brief 初始化运行查看器工作台并绑定全页事件与同步逻辑。 */
export async function initApp(doc = globalThis.document, deps = {}) {
  if (!doc) return null;
  const fetchFns = { ...api, ...deps };

  const state = {
    meta: null,
    activeTab: 'timeline',
    timelineLayout: 'split',
    selectedAgentId: null,
    onlyAnomalies: false,
    indexedThroughSeq: 0,
    minimapLoadedForSeq: -1,
    activeWakeupId: null,
    includeFullAudit: false,
    collapsedAgents: new Set(),
    hoveredTooltipItem: null,
    fetchedTimelineRange: null,
    fetchedStreamScopeKey: '',
    tabScopeKey: { timeline: '', diagnostics: '', 'events-sql': '' },
  };

  const viewport = new TimeViewport({ minTime: 0, maxTime: 86400, widthPx: 1000 });

  const el = {
    runIdLabel: doc.getElementById('run-id-label'),
    sourceKindBadge: doc.getElementById('source-kind-badge'),
    livenessBadge: doc.getElementById('liveness-badge'),
    toggleLiveSync: doc.getElementById('toggle-live-sync'),
    btnSyncNow: doc.getElementById('btn-sync-now'),
    watermarkLabel: doc.getElementById('watermark-label'),
    presetBar: doc.getElementById('preset-bar'),
    btnStepPrev: doc.getElementById('btn-step-prev'),
    btnStepNext: doc.getElementById('btn-step-next'),
    windowRangeLabel: doc.getElementById('window-range-label'),
    lodBadge: doc.getElementById('lod-badge'),
    agentFilterBar: doc.getElementById('agent-filter-bar'),
    jumpForm: doc.getElementById('jump-form'),
    jumpInput: doc.getElementById('jump-input'),
    statusBanner: doc.getElementById('status-banner'),
    panelTimeline: doc.getElementById('panel-timeline'),
    timelineLayoutSwitch: doc.getElementById('timeline-layout-switch'),
    minimapCanvas: doc.getElementById('minimap-canvas'),
    timelineCanvas: doc.getElementById('timeline-canvas'),
    timelineWrap: doc.getElementById('timeline-canvas-wrap'),
    timelineTooltip: doc.getElementById('timeline-tooltip'),
    activityStreamWrap: doc.getElementById('activity-stream-wrap'),
    btnExpandAll: doc.getElementById('btn-expand-all'),
    btnCollapseAll: doc.getElementById('btn-collapse-all'),
    btnZoomIn: doc.getElementById('btn-zoom-in'),
    btnZoomOut: doc.getElementById('btn-zoom-out'),
    diagnosticsRoot: doc.getElementById('diagnostics-root'),
    eventsSqlRoot: doc.getElementById('events-sql-root'),
    drawerAside: doc.getElementById('inspector-drawer'),
    drawerContent: doc.getElementById('drawer-content'),
    drawerResizer: doc.getElementById('drawer-resizer'),
    btnDrawerCollapse: doc.getElementById('btn-drawer-collapse'),
    btnLineage: doc.getElementById('btn-lineage'),
    lineageDialog: doc.getElementById('lineage-dialog'),
    lineageBody: doc.getElementById('lineage-body'),
    btnCloseLineage: doc.getElementById('btn-close-lineage'),
    btnOpenSource: doc.getElementById('btn-open-source'),
    welcomeScreen: doc.getElementById('welcome-screen'),
    btnWelcomePick: doc.getElementById('btn-welcome-pick'),
    welcomePathForm: doc.getElementById('welcome-path-form'),
    welcomePathInput: doc.getElementById('welcome-path-input'),
    welcomeRecentList: doc.getElementById('welcome-recent-list'),
    workspace: doc.getElementById('workspace'),
    dropOverlay: doc.getElementById('drop-overlay'),
    loadingOverlay: doc.getElementById('loading-overlay'),
    loadingOverlayText: doc.getElementById('loading-overlay-text'),
    sourceDialog: doc.getElementById('source-dialog'),
    dialogPathForm: doc.getElementById('dialog-path-form'),
    dialogPathInput: doc.getElementById('dialog-path-input'),
    dialogRecentList: doc.getElementById('dialog-recent-list'),
    btnCloseSource: doc.getElementById('btn-close-source'),
  };

  function showError(err) {
    if (!el.statusBanner) return;
    if (!err) {
      el.statusBanner.classList?.add('hidden');
      el.statusBanner.textContent = '';
      return;
    }
    el.statusBanner.textContent = err.message || String(err);
    el.statusBanner.classList?.remove('hidden');
  }

  function setLoadingOverlay(message) {
    if (!el.loadingOverlay) return;
    if (!message) {
      el.loadingOverlay.classList?.add('hidden');
      return;
    }
    showError(null);
    if (el.loadingOverlayText) el.loadingOverlayText.textContent = message;
    el.loadingOverlay.classList?.remove('hidden');
  }

  function yieldForPaint() {
    if (typeof globalThis.window?.requestAnimationFrame === 'function') {
      return new Promise((resolve) => globalThis.window.requestAnimationFrame(() => resolve()));
    }
    return Promise.resolve();
  }

  function currentScopeKey() {
    return `${Math.floor(viewport.viewStart)}:${Math.ceil(viewport.viewEnd)}:${state.selectedAgentId ?? 'all'}:${state.indexedThroughSeq}`;
  }

  function invalidateTabCaches() {
    state.tabScopeKey = { timeline: '', diagnostics: '', 'events-sql': '' };
    state.fetchedStreamScopeKey = '';
  }

  function syncDrawerCollapseButton() {
    if (!el.btnDrawerCollapse) return;
    const isCollapsed = Boolean(el.drawerAside?.classList?.contains?.('collapsed'));
    el.btnDrawerCollapse.textContent = isCollapsed ? '«' : '»';
  }

  function ensureDrawerOpen() {
    const wasCollapsed = Boolean(el.drawerAside?.classList?.contains?.('collapsed'));
    el.drawerAside?.classList?.remove('collapsed');
    syncDrawerCollapseButton();
    if (wasCollapsed) onResize();
  }

  async function openWakeup(
    wakeupId,
    includeFull = state.includeFullAudit,
    { persistIncludeFull = false, preserveTab = false } = {},
  ) {
    if (!wakeupId) return;
    ensureDrawerOpen();
    state.activeWakeupId = wakeupId;
    if (persistIncludeFull) {
      state.includeFullAudit = Boolean(includeFull);
      drawer.includeFullAudit = state.includeFullAudit;
    }
    drawer.setLoading(`正在加载唤醒 ${wakeupId}...`);
    try {
      const payload = await fetchFns.fetchWakeupDetail(wakeupId, { include_full: includeFull ? 1 : 0 });
      drawer.setWakeup(payload, { preserveTab: preserveTab || Boolean(includeFull) });
      showError(null);
    } catch (err) {
      if (err?.code !== 'ABORTED') {
        drawer.setError(err.message);
        showError(err);
      }
    }
  }

  async function openEvent(seq, fallbackWakeupId = null) {
    if (fallbackWakeupId && !seq) {
      await openWakeup(fallbackWakeupId);
      return;
    }
    if (!Number.isFinite(Number(seq))) return;
    ensureDrawerOpen();
    drawer.setLoading(`正在加载事件 #${seq}...`);
    try {
      const payload = await fetchFns.fetchEventDetail(seq);
      if (payload?.wakeup_id) {
        await openWakeup(payload.wakeup_id);
      } else {
        drawer.setEventDetail(payload);
      }
      showError(null);
    } catch (err) {
      if (err?.code !== 'ABORTED') {
        drawer.setError(err.message);
        showError(err);
      }
    }
  }

  const drawer = new InspectorDrawer(el.drawerContent, {
    includeFullAudit: state.includeFullAudit,
    onNavigateWakeup: (wid) => openWakeup(wid, state.includeFullAudit),
    onRequestFullAudit: (wid) => openWakeup(wid || state.activeWakeupId, true, { preserveTab: true }),
    onToggleIncludeFull: (flag) => {
      state.includeFullAudit = Boolean(flag);
      if (state.activeWakeupId && state.includeFullAudit && !drawer.wakeupPayload?.full_audit) {
        openWakeup(state.activeWakeupId, true, { persistIncludeFull: true, preserveTab: true });
      }
    },
    onToggleAnomalies: (flag) => {
      state.onlyAnomalies = Boolean(flag);
    },
    onSelectEvent: (seq) => openEvent(seq),
  });

  const diagnosticsView = new DiagnosticsView(el.diagnosticsRoot, {
    onOpenWakeup: (wid) => openWakeup(wid, state.includeFullAudit),
    onOpenEvent: (seq) => openEvent(seq),
    onOpenEventId: async (eid) => {
      try {
        const res = await fetchFns.fetchEvents({ q: eid, limit: 1 });
        const hit = res?.items?.[0];
        if (hit && Number.isFinite(Number(hit.event_seq))) {
          await openEvent(hit.event_seq, hit.wakeup_id || null);
          return;
        }
      } catch (err) {
        if (err?.code === 'ABORTED') return;
      }
      await switchTabAndFilterEvents(eid);
    },
    onJumpQuery: (q) => switchTabAndFilterEvents(q),
    onLoadMoreCommerce: async (cursor) => {
      try {
        const next = await fetchFns.fetchCommerce({
          start: viewport.viewStart,
          end: viewport.viewEnd,
          agent_id: state.selectedAgentId,
          cursor,
        });
        diagnosticsView.setData({ commerce: next, appendCommerce: true });
      } catch (err) {
        if (err?.code !== 'ABORTED') showError(err);
      }
    },
  });

  const eventsSqlView = new EventsSqlView(el.eventsSqlRoot, {
    onFilterEvents: async ({ types, q }) => {
      try {
        const res = await fetchFns.fetchEvents({
          start: viewport.viewStart,
          end: viewport.viewEnd,
          agent_id: state.selectedAgentId,
          types,
          q,
          cursor: 0,
        });
        eventsSqlView.setEventsPage(res, { append: false });
      } catch (err) {
        if (err?.code !== 'ABORTED') showError(err);
      }
    },
    onLoadMoreEvents: async ({ types, q, cursor }) => {
      try {
        const res = await fetchFns.fetchEvents({
          start: viewport.viewStart,
          end: viewport.viewEnd,
          agent_id: state.selectedAgentId,
          types,
          q,
          cursor,
        });
        eventsSqlView.setEventsPage(res, { append: true });
      } catch (err) {
        if (err?.code !== 'ABORTED') showError(err);
      }
    },
    onOpenEvent: (seq, wid) => openEvent(seq, wid),
    onOpenWakeup: (wid) => openWakeup(wid, state.includeFullAudit),
    onRunSql: async ({ sql, target }) => {
      try {
        const res = await fetchFns.postSql({ sql, target });
        eventsSqlView.setSqlResult(res);
      } catch (err) {
        if (err?.code !== 'ABORTED') eventsSqlView.setSqlError(err.message);
      }
    },
  });

  async function refreshStreamOnly({ cursor = 0, append = false } = {}) {
    if (!state.meta) return;
    try {
      const res = await fetchFns.fetchActivityStream({
        start: viewport.viewStart,
        end: viewport.viewEnd,
        agent_id: state.selectedAgentId,
        slot: activityStreamView.slotFilter,
        q: activityStreamView.queryFilter,
        include_rejected: activityStreamView.includeRejected ? 1 : 0,
        cursor,
        limit: 200,
      });
      if (!append) state.fetchedStreamScopeKey = currentScopeKey();
      activityStreamView.setPage(res, { append });
      showError(null);
    } catch (err) {
      if (err?.code !== 'ABORTED') showError(err);
    }
  }

  const activityStreamView = new ActivityStreamView(el.activityStreamWrap, {
    onFilterChange: () => refreshStreamOnly({ cursor: 0, append: false }),
    onLoadMore: ({ cursor }) => refreshStreamOnly({ cursor, append: true }),
    onSelectRow: async (row) => {
      if (!row) return;
      renderer.setSelectedActivity(row.activity_id || null, row.continuous_group_id || null);
      if (row.wakeup_id) {
        await openWakeup(row.wakeup_id, state.includeFullAudit);
      } else if (Number.isFinite(Number(row.event_seq))) {
        await openEvent(row.event_seq);
      }
    },
    onFocusRow: (row) => {
      if (!row || !Number.isFinite(Number(row.started_at))) return;
      const endAt = Math.max(Number(row.started_at) + 60, Number(row.ended_at || row.started_at));
      viewport.focusRange(Number(row.started_at), endAt);
    },
  });

  const renderer = new TimelineCanvasRenderer({
    minimapCanvas: el.minimapCanvas,
    timelineCanvas: el.timelineCanvas,
    viewport,
    onToggleAgent: (agentId) => {
      if (state.collapsedAgents.has(agentId)) state.collapsedAgents.delete(agentId);
      else state.collapsedAgents.add(agentId);
      renderer.setCollapsedAgents(state.collapsedAgents);
    },
    onSelect: async (item) => {
      if (!item) return;
      if (item.kind === 'activity' || item.kind === 'segment') {
        const aid = item.activityId || item.id || null;
        renderer.setSelectedActivity(aid, item.continuousGroupId || null);
        activityStreamView.setSelectedId(aid);
      } else {
        renderer.setSelectedActivity(null, null);
        activityStreamView.setSelectedId(null);
      }
      if (item.wakeupId) {
        await openWakeup(item.wakeupId, state.includeFullAudit);
        return;
      }
      if (Number.isFinite(item.seq)) {
        await openEvent(item.seq);
        return;
      }
      const queryTs = item.startTs ?? item.t;
      if (Number.isFinite(queryTs)) {
        try {
          const wkList = await fetchFns.fetchWakeups({
            start: Math.floor(queryTs) - 1800,
            end: Math.ceil(item.endTs ?? queryTs) + 1800,
            agent_id: item.agentId ?? state.selectedAgentId,
            only_anomalies: state.onlyAnomalies ? 1 : 0,
            limit: 10,
          });
          const nearest = wkList?.items?.[0];
          if (nearest?.wakeup_id) await openWakeup(nearest.wakeup_id, state.includeFullAudit);
        } catch (err) {
          if (err?.code !== 'ABORTED') showError(err);
        }
      }
    },
    onHover: (item, clientX, clientY) => {
      if (!el.timelineTooltip) return;
      if (!item || !item.tooltip) {
        el.timelineTooltip.classList?.add('hidden');
        return;
      }
      el.timelineTooltip.textContent = item.tooltip;
      el.timelineTooltip.style.left = `${Math.min((globalThis.innerWidth || 1200) - 390, clientX + 12)}px`;
      el.timelineTooltip.style.top = `${Math.max(50, clientY + 12)}px`;
      el.timelineTooltip.classList?.remove('hidden');
    },
  });

  function updateRangeHeader() {
    if (el.windowRangeLabel) {
      el.windowRangeLabel.textContent = formatRangeText(viewport.viewStart, viewport.viewEnd, viewport.timezone);
    }
    if (el.lodBadge) {
      el.lodBadge.textContent = viewport.lod;
    }
    if (el.presetBar?.querySelectorAll) {
      const isAll = viewport.viewStart <= viewport.minTime && viewport.viewEnd >= viewport.maxTime;
      for (const btn of el.presetBar.querySelectorAll('[data-preset]')) {
        const key = btn.dataset?.preset;
        const presetSpan = PRESET_SPANS[key];
        const matched =
          key === 'all'
            ? isAll
            : !isAll && Number.isFinite(presetSpan) && Math.abs(viewport.span - presetSpan) <= 2;
        btn.classList?.toggle('active', matched);
      }
    }
  }

  let refreshTimer = null;
  let streamOnlyTimer = null;
  let suppressViewportRefresh = false;

  function isCoveredByFetchedRange(vp) {
    const rec = state.fetchedTimelineRange;
    if (!rec) return false;
    if (
      rec.lod !== vp.lod ||
      rec.agentId !== state.selectedAgentId ||
      rec.seq !== state.indexedThroughSeq
    ) {
      return false;
    }
    const margin = Math.max(1, vp.span * 0.15);
    const leftOk = vp.viewStart <= vp.minTime + 1 || vp.viewStart >= rec.start + margin;
    const rightOk = vp.viewEnd >= vp.maxTime - 1 || vp.viewEnd <= rec.end - margin;
    return leftOk && rightOk && vp.viewStart >= rec.start && vp.viewEnd <= rec.end;
  }

  function hasFreshChartForViewport() {
    const rec = state.fetchedTimelineRange;
    if (!rec) return false;
    return (
      rec.lod === viewport.lod &&
      rec.agentId === state.selectedAgentId &&
      rec.seq === state.indexedThroughSeq &&
      viewport.viewStart >= rec.start &&
      viewport.viewEnd <= rec.end
    );
  }

  function scheduleStreamOnlyRefresh() {
    if (streamOnlyTimer) clearTimeout(streamOnlyTimer);
    streamOnlyTimer = setTimeout(() => {
      streamOnlyTimer = null;
      refreshStreamOnly({ cursor: 0, append: false });
    }, 80);
  }

  async function refreshActiveTab({ immediate = false, preserveEventsLimit = false } = {}) {
    updateRangeHeader();
    if (!state.meta) return;
    const run = async () => {
      const common = {
        start: viewport.viewStart,
        end: viewport.viewEnd,
        agent_id: state.selectedAgentId,
      };
      const scopeKey = currentScopeKey();
      try {
        if (state.activeTab === 'timeline') {
          const includeMinimap = state.minimapLoadedForSeq !== state.indexedThroughSeq ? 1 : 0;
          const needChart = state.timelineLayout !== 'table';
          const needStream = state.timelineLayout !== 'chart';
          const overscan = computeOverscanWindow(viewport);
          const fetchRange = {
            start: overscan.start,
            end: overscan.end,
            agent_id: state.selectedAgentId,
          };
          const tasks = [];
          const tlPromise =
            needChart || includeMinimap
              ? fetchFns.fetchTimeline({ ...fetchRange, width_px: viewport.widthPx, include_minimap: includeMinimap })
              : Promise.resolve(null);
          const srPromise = needChart
            ? fetchFns.fetchSeries({ ...fetchRange, width_px: viewport.widthPx })
            : Promise.resolve(null);
          const streamPromise = needStream
            ? fetchFns.fetchActivityStream({
                ...common,
                slot: activityStreamView.slotFilter,
                q: activityStreamView.queryFilter,
                include_rejected: activityStreamView.includeRejected ? 1 : 0,
                cursor: 0,
                limit: 200,
              })
            : Promise.resolve(null);
          tasks.push(tlPromise, srPromise, streamPromise);
          const [tl, sr, streamRes] = await Promise.all(tasks);
          if (includeMinimap && tl) state.minimapLoadedForSeq = state.indexedThroughSeq;
          if (needChart && tl && sr) {
            state.fetchedTimelineRange = {
              start: overscan.start,
              end: overscan.end,
              lod: tl?.lod || overscan.lod,
              agentId: state.selectedAgentId,
              seq: state.indexedThroughSeq,
            };
            renderer.setData({ timelineData: tl, seriesData: sr });
          } else if (tl?.minimap) {
            renderer.setData({ minimapData: tl.minimap });
          }
          if (needStream && streamRes) {
            state.fetchedStreamScopeKey = scopeKey;
            activityStreamView.setPage(streamRes, { append: false });
          }
          state.tabScopeKey.timeline = scopeKey;
        } else if (state.activeTab === 'diagnostics') {
          const [overview, memories, commerce] = await Promise.all([
            fetchFns.fetchOverview(common),
            fetchFns.fetchMemories(common),
            fetchFns.fetchCommerce({ ...common, cursor: 0 }),
          ]);
          diagnosticsView.setData({ overview, memories, commerce });
          state.tabScopeKey.diagnostics = scopeKey;
        } else if (state.activeTab === 'events-sql') {
          const evRes = await fetchFns.fetchEvents({
            ...common,
            types: eventsSqlView.typesFilter,
            q: eventsSqlView.queryFilter,
            cursor: 0,
            limit: preserveEventsLimit ? Math.max(100, eventsSqlView.events.length) : 100,
          });
          eventsSqlView.setEventsPage(evRes, { append: false });
          state.tabScopeKey['events-sql'] = scopeKey;
        }
        showError(null);
      } catch (err) {
        if (err?.code !== 'ABORTED') showError(err);
      }
    };

    if (immediate) {
      if (refreshTimer) clearTimeout(refreshTimer);
      if (streamOnlyTimer) clearTimeout(streamOnlyTimer);
      await run();
      return;
    }
    if (refreshTimer) clearTimeout(refreshTimer);
    refreshTimer = setTimeout(run, 80);
  }

  async function setTimelineLayout(mode) {
    const valid = mode === 'table' || mode === 'chart' ? mode : 'split';
    state.timelineLayout = valid;
    if (el.panelTimeline) {
      el.panelTimeline.dataset.layout = valid;
      el.panelTimeline.setAttribute?.('data-layout', valid);
    }
    if (el.timelineLayoutSwitch?.querySelectorAll) {
      for (const btn of el.timelineLayoutSwitch.querySelectorAll('[data-timeline-layout]')) {
        btn.classList?.toggle('active', btn.dataset?.timelineLayout === valid);
      }
    }
    if (valid !== 'table') {
      onResize();
      renderer.invalidateLayout();
      renderer.render();
    }
    if (!state.meta || state.activeTab !== 'timeline') return;
    const needChartRefresh = valid !== 'table' && !hasFreshChartForViewport();
    const needStreamRefresh = valid !== 'chart' && state.fetchedStreamScopeKey !== currentScopeKey();
    if (needChartRefresh) {
      await refreshActiveTab({ immediate: true });
    } else if (needStreamRefresh) {
      await refreshStreamOnly({ cursor: 0, append: false });
    }
  }

  function renderAgentsBar(agents) {
    if (!el.agentFilterBar) return;
    const allActive = state.selectedAgentId === null ? 'active' : '';
    const pills = [
      `<button type="button" class="agent-pill ${allActive}" data-agent-id="">全部</button>`,
      ...(agents || []).map(
        (a) => `<button type="button" class="agent-pill ${state.selectedAgentId === a.agent_id ? 'active' : ''}" data-agent-id="${escapeHtml(a.agent_id)}">
          <i class="agent-dot" style="background:${escapeHtml(a.color || '#58a6ff')}"></i>
          <span>${escapeHtml(a.name)}</span>
        </button>`,
      ),
    ];
    el.agentFilterBar.innerHTML = pills.join('');
  }

  function applyUnloadedMeta(meta) {
    syncController.stop();
    state.meta = null;
    state.indexedThroughSeq = 0;
    state.minimapLoadedForSeq = -1;
    state.activeWakeupId = null;
    state.fetchedTimelineRange = null;
    invalidateTabCaches();
    if (el.runIdLabel) el.runIdLabel.textContent = '未打开目录';
    if (el.sourceKindBadge) el.sourceKindBadge.textContent = '—';
    if (el.watermarkLabel) el.watermarkLabel.textContent = 'seq —';
    if (el.livenessBadge) {
      el.livenessBadge.textContent = 'idle';
      el.livenessBadge.className = 'badge badge-muted';
    }
    if (el.toggleLiveSync) el.toggleLiveSync.checked = false;
    el.workspace?.classList?.add('hidden');
    el.welcomeScreen?.classList?.remove('hidden');
    if (el.welcomeRecentList) {
      el.welcomeRecentList.innerHTML = buildRecentRunsHtml(meta?.recent_runs);
    }
  }

  function applyMeta(meta, { initial = false } = {}) {
    if (isUnloadedMeta(meta)) {
      applyUnloadedMeta(meta);
      return;
    }
    const switched =
      initial || !state.meta || state.meta.run_id !== meta.run_id || state.meta.source_path !== meta.source_path;
    const prevSeq = switched ? 0 : state.indexedThroughSeq;
    state.meta = meta;
    state.indexedThroughSeq = Number(meta.indexed_through_seq || 0);

    el.welcomeScreen?.classList?.add('hidden');
    el.workspace?.classList?.remove('hidden');

    const tz = meta.timezone || 'UTC';
    suppressViewportRefresh = true;
    try {
      viewport.setTimezone(tz);
      drawer.setTimezone(tz);
      diagnosticsView.setTimezone(tz);
      eventsSqlView.setTimezone(tz);
      activityStreamView.setTimezone(tz);
      eventsSqlView.setSourceKind(meta.source_kind);

      if (el.runIdLabel) el.runIdLabel.textContent = meta.run_id || '—';
      if (el.sourceKindBadge) el.sourceKindBadge.textContent = meta.source_kind || '—';
      if (el.watermarkLabel) {
        el.watermarkLabel.textContent = `seq ${state.indexedThroughSeq}/${meta.total_events ?? state.indexedThroughSeq}`;
      }

      const liveStatus = meta.liveness?.liveness || (meta.source_kind === 'export' ? 'export' : 'unknown');
      if (el.livenessBadge) {
        el.livenessBadge.textContent = liveStatus;
        el.livenessBadge.className = `badge ${
          liveStatus === 'running' || liveStatus === 'waiting_for_model'
            ? 'badge-ok'
            : liveStatus === 'stale'
              ? 'badge-warn'
              : 'badge-muted'
        }`;
      }

      const minAt = meta.data_range?.first_at ?? meta.window?.start ?? 0;
      const maxAt = Math.max(minAt + 60, meta.data_range?.last_at ?? meta.window?.end ?? minAt + 86400);

      if (switched) {
        state.selectedAgentId = null;
        state.minimapLoadedForSeq = -1;
        state.fetchedTimelineRange = null;
        state.activeWakeupId = null;
        invalidateTabCaches();
        state.collapsedAgents.clear();
        renderer.setCollapsedAgents(state.collapsedAgents);
        renderer.setSelectedActivity(null, null);
        activityStreamView.setSelectedId(null);
        el.drawerAside?.classList?.add('collapsed');
        syncDrawerCollapseButton();
        drawer.mode = 'empty';
        drawer.wakeupPayload = null;
        drawer.eventPayload = null;
        drawer.render();
        renderAgentsBar(meta.agents || []);
        onResize();
        viewport.setBounds(minAt, maxAt);
        if (maxAt - minAt > 86400) viewport.applyPreset('day', maxAt - 43200);
        else viewport.applyPreset('all');

        const liveDefault = isLiveCapable(meta);
        if (el.toggleLiveSync) el.toggleLiveSync.checked = liveDefault;
        syncController.setEnabled(liveDefault);
      } else if (state.indexedThroughSeq > prevSeq) {
        invalidateTabCaches();
        const wasAtRight = viewport.isAtRightEdge();
        viewport.setBounds(minAt, maxAt, { extendRight: wasAtRight });
      }
    } finally {
      suppressViewportRefresh = false;
    }

    if (switched) {
      refreshActiveTab({ immediate: true });
    } else if (state.indexedThroughSeq > prevSeq) {
      refreshActiveTab({ immediate: true, preserveEventsLimit: true });
    }
  }

  const syncController = createSyncController({
    fetchMetaFn: fetchFns.fetchMeta,
    onMeta: (meta) => applyMeta(meta, { initial: false }),
    onError: (err) => showError(err),
  });

  async function switchTab(tabName) {
    state.activeTab = tabName;
    if (doc.querySelectorAll) {
      for (const btn of doc.querySelectorAll('.stage-tab')) {
        const active = btn.dataset.tab === tabName;
        btn.classList?.toggle('active', active);
        btn.setAttribute?.('aria-selected', String(active));
      }
      for (const panel of doc.querySelectorAll('.stage-panel')) {
        panel.classList?.toggle('active', panel.id === `panel-${tabName}`);
      }
    }
    if (tabName === 'timeline' && state.timelineLayout !== 'table') {
      onResize();
      renderer.render();
    }
    if (state.meta && state.tabScopeKey[tabName] === currentScopeKey()) {
      const needChart = tabName === 'timeline' && state.timelineLayout !== 'table' && !hasFreshChartForViewport();
      const needStream =
        tabName === 'timeline' &&
        state.timelineLayout !== 'chart' &&
        state.fetchedStreamScopeKey !== currentScopeKey();
      if (!needChart && !needStream) {
        updateRangeHeader();
        return;
      }
    }
    await refreshActiveTab({ immediate: true });
  }

  async function switchTabAndFilterEvents(query) {
    eventsSqlView.queryFilter = String(query || '');
    state.tabScopeKey['events-sql'] = '';
    await switchTab('events-sql');
  }

  async function handleJump(raw) {
    const target = parseJumpTarget(raw);
    if (!target) return;
    if (target.kind === 'seq') {
      await openEvent(target.seq);
    } else if (target.kind === 'wakeup') {
      await openWakeup(target.wakeupId, state.includeFullAudit);
    } else {
      await switchTabAndFilterEvents(target.q);
    }
  }

  // 绑定视口监听、按钮与快捷键
  viewport.subscribe((vp, reason) => {
    renderer.invalidateLayout();
    renderer.scheduleRender();
    if (suppressViewportRefresh) return;
    if (reason === 'resize') {
      updateRangeHeader();
      if (state.activeTab === 'timeline' && state.timelineLayout !== 'table' && vp.lod === 'macro') {
        refreshActiveTab();
      }
      return;
    }
    if (reason === 'preset' || reason === 'focus' || reason === 'brush') {
      refreshActiveTab({ immediate: true });
      return;
    }
    if (state.activeTab === 'timeline' && reason === 'pan' && isCoveredByFetchedRange(vp)) {
      updateRangeHeader();
      if (state.timelineLayout !== 'chart') {
        scheduleStreamOnlyRefresh();
      }
      return;
    }
    refreshActiveTab();
  });

  if (el.timelineLayoutSwitch?.addEventListener) {
    el.timelineLayoutSwitch.addEventListener('click', (ev) => {
      const btn = ev.target?.closest?.('[data-timeline-layout]');
      if (!btn?.dataset?.timelineLayout) return;
      setTimelineLayout(btn.dataset.timelineLayout);
    });
  }

  if (el.presetBar?.addEventListener) {
    el.presetBar.addEventListener('click', (ev) => {
      const btn = ev.target?.closest?.('[data-preset]');
      if (!btn) return;
      for (const b of el.presetBar.querySelectorAll('[data-preset]')) b.classList?.remove('active');
      btn.classList?.add('active');
      viewport.applyPreset(btn.dataset.preset);
    });
  }

  el.btnStepPrev?.addEventListener?.('click', () => viewport.panByFraction(-0.5));
  el.btnStepNext?.addEventListener?.('click', () => viewport.panByFraction(0.5));
  el.btnZoomIn?.addEventListener?.('click', () => viewport.zoomAt(viewport.widthPx / 2, 0.6));
  el.btnZoomOut?.addEventListener?.('click', () => viewport.zoomAt(viewport.widthPx / 2, 1.5));
  el.btnExpandAll?.addEventListener?.('click', () => {
    state.collapsedAgents.clear();
    renderer.setCollapsedAgents(state.collapsedAgents);
  });
  el.btnCollapseAll?.addEventListener?.('click', () => {
    for (const a of state.meta?.agents || []) state.collapsedAgents.add(a.agent_id);
    renderer.setCollapsedAgents(state.collapsedAgents);
  });

  el.agentFilterBar?.addEventListener?.('click', (ev) => {
    const btn = ev.target?.closest?.('[data-agent-id]');
    if (!btn) return;
    const raw = btn.dataset.agentId;
    state.selectedAgentId = raw === '' ? null : Number(raw);
    renderAgentsBar(state.meta?.agents || []);
    refreshActiveTab({ immediate: true });
  });

  el.toggleLiveSync?.addEventListener?.('change', (ev) => {
    syncController.setEnabled(Boolean(ev.target.checked));
  });
  el.btnSyncNow?.addEventListener?.('click', () => syncController.tick(true));

  el.jumpForm?.addEventListener?.('submit', (ev) => {
    ev.preventDefault();
    handleJump(el.jumpInput?.value);
  });

  if (doc.querySelectorAll) {
    for (const tabBtn of doc.querySelectorAll('.stage-tab')) {
      tabBtn.addEventListener?.('click', () => switchTab(tabBtn.dataset.tab));
    }
  }

  el.btnDrawerCollapse?.addEventListener?.('click', () => {
    el.drawerAside?.classList?.toggle('collapsed');
    syncDrawerCollapseButton();
    const wrapW = el.timelineWrap?.clientWidth || 1200;
    viewport.setWidth(Math.max(200, wrapW - DEFAULT_LABEL_WIDTH));
  });

  if (el.drawerResizer?.addEventListener && typeof globalThis.window !== 'undefined') {
    let resizing = false;
    el.drawerResizer.addEventListener('mousedown', () => {
      resizing = true;
    });
    globalThis.window.addEventListener('mousemove', (ev) => {
      if (!resizing || !el.drawerAside) return;
      const newW = Math.max(280, Math.min(900, (globalThis.innerWidth || 1400) - ev.clientX));
      el.drawerAside.style.width = `${newW}px`;
      const wrapW = el.timelineWrap?.clientWidth || 1000;
      viewport.setWidth(Math.max(200, wrapW - DEFAULT_LABEL_WIDTH));
    });
    globalThis.window.addEventListener('mouseup', () => {
      resizing = false;
    });
  }

  el.btnLineage?.addEventListener?.('click', () => {
    if (el.lineageBody) el.lineageBody.innerHTML = buildLineageHtml(state.meta);
    el.lineageDialog?.showModal?.();
  });
  el.btnCloseLineage?.addEventListener?.('click', () => el.lineageDialog?.close?.());

  function handleDesktopDropResult(res) {
    el.dropOverlay?.classList?.add('hidden');
    setLoadingOverlay(null);
    if (res?.cancelled) return;
    if (res?.ok && res.meta) {
      showError(null);
      el.sourceDialog?.close?.();
      applyMeta(res.meta, { initial: true });
    } else if (res?.error) {
      showError(new Error(res.error));
    }
  }

  async function openSourceByPath(rawPath) {
    const clean = String(rawPath || '').trim();
    if (!clean) return;
    setLoadingOverlay(`正在打开目录并同步观察索引：${clean} ...`);
    await yieldForPaint();
    try {
      const nextMeta = await fetchFns.postOpenSource({ path: clean });
      showError(null);
      el.sourceDialog?.close?.();
      applyMeta(nextMeta, { initial: true });
    } catch (err) {
      if (err?.code !== 'ABORTED') showError(err);
    } finally {
      setLoadingOverlay(null);
    }
  }

  async function openSourcePickerDialog() {
    if (el.dialogRecentList) el.dialogRecentList.innerHTML = '<div class="empty-state">正在扫描近期运行...</div>';
    el.sourceDialog?.showModal?.();
    try {
      const info = await fetchFns.fetchSources();
      if (el.dialogPathInput && info?.current_path) el.dialogPathInput.value = info.current_path;
      if (el.dialogRecentList) el.dialogRecentList.innerHTML = buildRecentRunsHtml(info?.recent_runs);
    } catch (err) {
      if (err?.code !== 'ABORTED' && el.dialogRecentList) {
        el.dialogRecentList.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
      }
    }
  }

  async function triggerPickOrDialog() {
    const pyApi = globalThis.window?.pywebview?.api;
    if (typeof pyApi?.pick_folder_path === 'function') {
      try {
        const picked = await pyApi.pick_folder_path();
        if (picked?.cancelled) return;
        if (picked?.ok && picked.path) {
          await openSourceByPath(picked.path);
        } else if (picked?.error) {
          showError(new Error(picked.error));
        }
      } catch (err) {
        showError(err);
      }
      return;
    }
    if (typeof pyApi?.pick_folder === 'function') {
      try {
        handleDesktopDropResult(await pyApi.pick_folder());
      } catch (err) {
        showError(err);
      }
      return;
    }
    await openSourcePickerDialog();
  }

  el.btnOpenSource?.addEventListener?.('click', triggerPickOrDialog);
  el.btnWelcomePick?.addEventListener?.('click', triggerPickOrDialog);
  el.btnCloseSource?.addEventListener?.('click', () => el.sourceDialog?.close?.());
  el.welcomePathForm?.addEventListener?.('submit', (ev) => {
    ev.preventDefault?.();
    openSourceByPath(el.welcomePathInput?.value);
  });
  el.dialogPathForm?.addEventListener?.('submit', (ev) => {
    ev.preventDefault?.();
    openSourceByPath(el.dialogPathInput?.value);
  });
  for (const listEl of [el.welcomeRecentList, el.dialogRecentList]) {
    listEl?.addEventListener?.('click', (ev) => {
      const btn = ev.target?.closest?.('[data-source-path]');
      if (btn?.dataset?.sourcePath) openSourceByPath(btn.dataset.sourcePath);
    });
  }

  let dragDepth = 0;
  const hasFilePayload = (ev) => {
    const types = ev?.dataTransfer?.types;
    return !types || Array.from(types).includes('Files');
  };
  const onDragEnter = (ev) => {
    if (!hasFilePayload(ev)) return;
    ev.preventDefault?.();
    dragDepth += 1;
    el.dropOverlay?.classList?.remove('hidden');
  };
  const onDragOver = (ev) => {
    if (!hasFilePayload(ev)) return;
    ev.preventDefault?.();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
  };
  const onDragLeave = (ev) => {
    if (!hasFilePayload(ev)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) el.dropOverlay?.classList?.add('hidden');
  };
  function probeManifestEntry(dirEntry, candidates, onFound, onMissing) {
    let idx = 0;
    const tryNext = () => {
      if (idx >= candidates.length) {
        onMissing();
        return;
      }
      const rel = candidates[idx];
      idx += 1;
      const slash = rel.indexOf('/');
      const trySubDir = () => {
        if (slash > 0 && typeof dirEntry.getDirectory === 'function') {
          const subName = rel.slice(0, slash);
          const leafName = rel.slice(slash + 1);
          dirEntry.getDirectory(
            subName,
            { create: false },
            (subEntry) => subEntry.getFile(leafName, { create: false }, onFound, tryNext),
            tryNext,
          );
          return;
        }
        tryNext();
      };
      dirEntry.getFile(rel, { create: false }, onFound, trySubDir);
    };
    tryNext();
  }

  const onDrop = (ev) => {
    dragDepth = 0;
    el.dropOverlay?.classList?.add('hidden');
    if (!hasFilePayload(ev)) return;
    ev.preventDefault?.();
    const pyApi = globalThis.window?.pywebview?.api;
    if (!pyApi) {
      showError(new Error('External browser hides local paths; use tools\\run_viewer.cmd desktop window for drag-and-drop or select below.'));
      openSourcePickerDialog();
      return;
    }
    const entry = ev.dataTransfer?.items?.[0]?.webkitGetAsEntry?.();
    const postWithObjects = globalThis.window?.chrome?.webview?.postMessageWithAdditionalObjects;
    if (entry?.isDirectory && typeof entry.getFile === 'function' && typeof postWithObjects === 'function') {
      probeManifestEntry(
        entry,
        ['manifest.json', 'export/manifest.json', 'run/manifest.json'],
        (fileEntry) => {
          fileEntry.file(
            async (manifestFile) => {
              setLoadingOverlay(`正在打开拖入目录并同步观察索引：${entry.name} ...`);
              await yieldForPaint();
              try {
                postWithObjects('FilesDropped', [manifestFile]);
                handleDesktopDropResult(await pyApi.consume_dropped_probe());
              } catch (err) {
                showError(err);
              } finally {
                setLoadingOverlay(null);
              }
            },
            () => showError(new Error(`Unable to read manifest.json inside dropped folder: ${entry.name}`)),
          );
        },
        () => showError(new Error(`Dropped folder does not contain manifest.json: ${entry.name}`)),
      );
    }
  };
  doc.addEventListener?.('dragenter', onDragEnter);
  doc.addEventListener?.('dragover', onDragOver);
  doc.addEventListener?.('dragleave', onDragLeave);
  doc.addEventListener?.('drop', onDrop);
  if (typeof globalThis.window !== 'undefined') {
    globalThis.window.__worldmockOnDesktopDrop = handleDesktopDropResult;
  }

  const onKeyDown = (ev) => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tag = ev.target?.tagName?.toUpperCase?.();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (viewport.handleKey(ev.key, { shiftKey: ev.shiftKey })) {
      ev.preventDefault?.();
    }
  };
  doc.addEventListener?.('keydown', onKeyDown);

  const onResize = () => {
    const wrapW = el.timelineWrap?.clientWidth || 1200;
    viewport.setWidth(Math.max(200, wrapW - DEFAULT_LABEL_WIDTH));
  };
  if (typeof globalThis.window !== 'undefined') {
    globalThis.window.addEventListener?.('resize', onResize);
  }
  onResize();

  try {
    const initialMeta = await fetchFns.fetchMeta({ sync: false });
    applyMeta(initialMeta, { initial: true });
  } catch (err) {
    if (err?.code !== 'ABORTED') showError(err);
  }

  return {
    state,
    viewport,
    drawer,
    diagnosticsView,
    eventsSqlView,
    activityStreamView,
    renderer,
    syncController,
    openWakeup,
    openEvent,
    handleJump,
    switchTab,
    setTimelineLayout,
    applyMeta,
    refreshActiveTab,
    openSourceByPath,
    triggerPickOrDialog,
    destroy: () => {
      syncController.stop();
      if (refreshTimer) clearTimeout(refreshTimer);
      if (streamOnlyTimer) clearTimeout(streamOnlyTimer);
      activityStreamView.destroy?.();
      renderer.destroy?.();
      doc.removeEventListener?.('keydown', onKeyDown);
      doc.removeEventListener?.('dragenter', onDragEnter);
      doc.removeEventListener?.('dragover', onDragOver);
      doc.removeEventListener?.('dragleave', onDragLeave);
      doc.removeEventListener?.('drop', onDrop);
      if (typeof globalThis.window !== 'undefined') {
        globalThis.window.removeEventListener?.('resize', onResize);
        delete globalThis.window.__worldmockOnDesktopDrop;
      }
    },
  };
}

if (typeof document !== 'undefined' && document.getElementById('app-shell')) {
  initApp(document);
}
