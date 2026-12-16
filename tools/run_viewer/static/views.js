/** @brief 主舞台第二、三视角：记忆足迹与长程诊断（DiagnosticsView）及事件流与只读 SQL 审计（EventsSqlView）。 */

import { escapeHtml } from './drawer.js';

const CALL_CLASS_LABELS = Object.freeze({
  fresh_decision_turn: '首轮决策',
  turn_with_history: '日会话续轮',
  truncation_retry: '截断重试',
  search_session: '搜索子会话',
  assistant_session: '个人助手子会话',
  content_filter: '内容过滤重抽',
  consolidation: '记忆巩固',
  reflection: '反思',
  plan_day: '今日计划',
  memory_digest: '回顾整理',
});

const PALATE_LABELS = Object.freeze({
  fatigued: '吃腻',
  store_fatigued: '店腻',
  familiar: '吃顺口',
});

const viewTimeFormatters = new Map();

function formatTime(ts, timezone = 'UTC') {
  if (!Number.isFinite(Number(ts))) return '—';
  try {
    const tz = timezone || 'UTC';
    let fmt = viewTimeFormatters.get(tz);
    if (!fmt) {
      fmt = new Intl.DateTimeFormat('zh-CN', {
        timeZone: tz,
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hourCycle: 'h23',
      });
      viewTimeFormatters.set(tz, fmt);
    }
    return fmt.format(new Date(Number(ts) * 1000));
  } catch {
    return String(ts);
  }
}

function formatYuan(fen) {
  if (!Number.isFinite(Number(fen))) return '—';
  return `${(Number(fen) / 100).toFixed(2)} 元`;
}

function formatJson(val) {
  if (val === undefined || val === null) return '';
  if (typeof val === 'string') return val;
  try {
    return JSON.stringify(val);
  } catch {
    return String(val);
  }
}

const INLINE_CHIP_LIMIT = 4;
const EXPAND_CHIP_STEP = 60;

function renderSingleEventChip(id, labelPrefix = '#') {
  const isSeq = /^\d+$/.test(String(id));
  return `<button type="button" class="tag-link" data-action="${isSeq ? 'open-seq' : 'search-event-id'}" data-val="${escapeHtml(id)}">${escapeHtml(`${labelPrefix}${id}`)}</button>`;
}

/** @brief 记忆、足迹与长程诊断主舞台视图。 */
export class DiagnosticsView {
  constructor(rootEl, callbacks = {}) {
    this.rootEl = rootEl;
    this.callbacks = callbacks;
    this.timezone = callbacks.timezone || 'UTC';
    this.section = 'all'; // 'all' | 'memories' | 'commerce' | 'overview'
    this.digestTier = 'all'; // 'all' | 'year' | 'month' | 'day'
    this.overviewData = null;
    this.memoriesData = null;
    this.commerceData = null;
    this.ledgerItems = [];
    this.orderItems = [];
    this.dietItems = [];
    this.commerceNextCursor = null;
    this.dayDigestLimit = 7;
    this.planLimit = 12;
    this.errandLimit = 20;
    this.episodeLimit = 50;
    this.commerceRowLimit = 20;
    this._chipSeq = 0;
    this._chipGroups = new Map();
    this._chipExpanded = new Map();

    this._bindEvents();
  }

  _renderEventChips(ids, labelPrefix = '#', maxInline = INLINE_CHIP_LIMIT, scopeKey = '') {
    if (!Array.isArray(ids) || !ids.length) return '';
    const key = scopeKey || `cg-${this._chipSeq++}`;
    const shown = Math.min(ids.length, Math.max(maxInline, this._chipExpanded.get(key) ?? maxInline));
    const head = ids.slice(0, shown).map((id) => renderSingleEventChip(id, labelPrefix)).join('');
    if (ids.length <= shown) return head;
    this._chipGroups.set(key, { prefix: labelPrefix, ids, shown });
    return `${head}<button type="button" class="tag-link" data-action="expand-chip-group" data-group-key="${escapeHtml(key)}">+${ids.length - shown} 条</button>`;
  }

  setTimezone(timezone) {
    if (timezone) this.timezone = timezone;
  }

  setData({ overview, memories, commerce, appendCommerce = false } = {}) {
    if (overview !== undefined) this.overviewData = overview;
    if (memories !== undefined) {
      this.memoriesData = memories;
      this.dayDigestLimit = 7;
      this.planLimit = 12;
      this.errandLimit = 20;
      this.episodeLimit = 50;
      this._chipExpanded.clear();
    }
    if (commerce !== undefined) {
      this.commerceData = commerce;
      if (appendCommerce) {
        this.ledgerItems = [...this.ledgerItems, ...(commerce?.ledger || [])];
        this.orderItems = [...this.orderItems, ...(commerce?.orders || [])];
        this.dietItems = [...this.dietItems, ...(commerce?.diet_palate || [])];
        this.commerceRowLimit = Math.max(this.commerceRowLimit, this.ledgerItems.length);
      } else {
        this.ledgerItems = [...(commerce?.ledger || [])];
        this.orderItems = [...(commerce?.orders || [])];
        this.dietItems = [...(commerce?.diet_palate || [])];
        this.commerceRowLimit = 20;
      }
      this.commerceNextCursor = commerce?.next_cursor ?? null;
    }
    this.render();
  }

  _bindEvents() {
    if (!this.rootEl?.addEventListener) return;
    this.rootEl.addEventListener('click', (ev) => {
      const target = ev.target?.closest ? ev.target.closest('[data-action]') : null;
      if (!target) return;
      const action = target.dataset.action;
      if (action === 'diag-section') {
        this.section = target.dataset.section || 'all';
        this.render();
      } else if (action === 'digest-tier') {
        this.digestTier = target.dataset.tier || 'all';
        this.render();
      } else if (action === 'open-wakeup') {
        const wid = target.dataset.wakeupId;
        if (wid && this.callbacks.onOpenWakeup) this.callbacks.onOpenWakeup(wid);
      } else if (action === 'open-seq') {
        const seq = Number(target.dataset.val || target.dataset.seq);
        if (Number.isFinite(seq) && this.callbacks.onOpenEvent) this.callbacks.onOpenEvent(seq);
      } else if (action === 'search-event-id') {
        const eid = target.dataset.val;
        if (eid && this.callbacks.onOpenEventId) this.callbacks.onOpenEventId(eid);
        else if (eid && this.callbacks.onJumpQuery) this.callbacks.onJumpQuery(eid);
      } else if (action === 'load-more-commerce') {
        if (this.commerceNextCursor !== null && this.callbacks.onLoadMoreCommerce) {
          this.callbacks.onLoadMoreCommerce(this.commerceNextCursor);
        }
      } else if (action === 'expand-chip-group') {
        const key = target.dataset.groupKey;
        const grp = key ? this._chipGroups.get(key) : null;
        if (!grp) return;
        const prevShown = grp.shown;
        const nextShown = Math.min(grp.ids.length, prevShown + EXPAND_CHIP_STEP);
        grp.shown = nextShown;
        this._chipExpanded.set(key, nextShown);
        const batch = grp.ids.slice(prevShown, nextShown);
        const remain = grp.ids.length - nextShown;
        const html = batch.map((id) => renderSingleEventChip(id, grp.prefix)).join('');
        if (typeof target.insertAdjacentHTML === 'function') {
          target.insertAdjacentHTML('beforebegin', html);
          if (remain > 0) {
            target.textContent = `+${remain} 条`;
          } else {
            this._chipGroups.delete(key);
            target.remove?.();
          }
        } else {
          this.render();
        }
      } else if (action === 'load-more-day-digests') {
        this.dayDigestLimit += 30;
        this.render();
      } else if (action === 'load-more-plans') {
        this.planLimit += 100;
        this.render();
      } else if (action === 'load-more-errands') {
        this.errandLimit += 100;
        this.render();
      } else if (action === 'load-more-episodes') {
        this.episodeLimit += 100;
        this.render();
      } else if (action === 'expand-commerce-rows') {
        this.commerceRowLimit += 100;
        this.render();
      }
    });
  }

  _renderOverviewSection() {
    const ov = this.overviewData;
    if (!ov) return '<div class="card"><div class="empty-state">等待加载宏观诊断总览...</div></div>';
    const s = ov.summary || {};
    const acceptPct = Number.isFinite(Number(s.accept_rate)) ? `${(Number(s.accept_rate) * 100).toFixed(1)}%` : '—';
    const balances = (s.current_balances || [])
      .map((b) => `${escapeHtml(b.name)}: ${escapeHtml(formatYuan(b.balance_fen))}`)
      .join(' · ');

    const dailyRows = (ov.daily_model_usage || [])
      .map((d) => {
        const hitPct = Number.isFinite(Number(d.cache_hit_ratio)) ? `${(Number(d.cache_hit_ratio) * 100).toFixed(1)}%` : '—';
        const classBreakdown = Object.entries(d.by_class || {})
          .filter(([, v]) => (v?.requests || 0) > 0)
          .map(([k, v]) => `${CALL_CLASS_LABELS[k] || k}:${v.requests}`)
          .join(' · ');
        return `<tr>
          <td class="mono-meta">${escapeHtml(d.local_date)}</td>
          <td class="mono-meta">${escapeHtml(d.prompt_tokens)}</td>
          <td class="mono-meta">${escapeHtml(d.cached_tokens)} (${hitPct})</td>
          <td class="mono-meta">${escapeHtml(d.completion_tokens)}</td>
          <td class="mono-meta">${escapeHtml(d.compaction_count)} / ${escapeHtml(d.truncation_retry_count)}</td>
          <td>${escapeHtml(classBreakdown || '—')}</td>
        </tr>`;
      })
      .join('');

    const rejRows = (ov.rejection_leaderboard || [])
      .map((r) => `<tr class="clickable" data-action="${r.latest_wakeup_id ? 'open-wakeup' : 'open-seq'}" data-wakeup-id="${escapeHtml(r.latest_wakeup_id || '')}" data-seq="${escapeHtml(r.latest_seq || '')}">
          <td><span class="badge badge-danger">${escapeHtml(r.error_code)}</span></td>
          <td class="mono-meta">${escapeHtml(r.count)}</td>
          <td class="mono-meta">${escapeHtml((r.agent_ids || []).join(','))}</td>
          <td>${escapeHtml(r.sample_reason || '')}</td>
          <td>${r.latest_wakeup_id ? `<button type="button" class="mini-btn" data-action="open-wakeup" data-wakeup-id="${escapeHtml(r.latest_wakeup_id)}">穿透 ${escapeHtml(r.latest_wakeup_id)}</button>` : `#${escapeHtml(r.latest_seq)}`}</td>
        </tr>`)
      .join('');

    const actRows = (ov.activity_breakdown || [])
      .map((a) => `<tr>
          <td>${escapeHtml(a.label || a.kind)}</td>
          <td class="mono-meta">${escapeHtml(a.count)}</td>
          <td class="mono-meta">${escapeHtml((Number(a.total_seconds || 0) / 3600).toFixed(2))} h</td>
        </tr>`)
      .join('');

    return `
      <div class="card">
        <div class="card-header">
          <span class="card-title">长程模型成本与拒绝诊断</span>
          <span class="mono-meta">${balances || ''}</span>
        </div>
        <div class="kv-grid" style="margin-bottom:10px;">
          <div class="kv-item"><div class="kv-label">事件 / 唤醒</div><div class="kv-value">${escapeHtml(s.event_count ?? 0)} / ${escapeHtml(s.wakeup_count ?? 0)}</div></div>
          <div class="kv-item"><div class="kv-label">Compaction</div><div class="kv-value">${escapeHtml(s.compaction_count ?? 0)}</div></div>
          <div class="kv-item"><div class="kv-label">行动接受率</div><div class="kv-value">${escapeHtml(acceptPct)} (${escapeHtml(s.action_accepted ?? 0)}/${escapeHtml(s.action_requested ?? 0)})</div></div>
          <div class="kv-item"><div class="kv-label">被拒行动</div><div class="kv-value" style="color:var(--danger);">${escapeHtml(s.action_rejected ?? 0)}</div></div>
          <div class="kv-item"><div class="kv-label">累计消费</div><div class="kv-value">${escapeHtml(formatYuan(s.total_spent_fen))}</div></div>
        </div>
        <h4 style="margin:8px 0 4px;">日度模型令牌与缓存命中</h4>
        <table class="data-table">
          <thead><tr><th>日期</th><th>Prompt</th><th>Cached (命中率)</th><th>Completion</th><th>Compaction/重试</th><th>调用分类分布</th></tr></thead>
          <tbody>${dailyRows || '<tr><td colspan="6" class="empty-state">无模型调用记录</td></tr>'}</tbody>
        </table>
        <h4 style="margin:12px 0 4px;">action_rejected 错因排行榜</h4>
        <table class="data-table">
          <thead><tr><th>错误码</th><th>次数</th><th>人物</th><th>样例原因</th><th>穿透</th></tr></thead>
          <tbody>${rejRows || '<tr><td colspan="5" class="empty-state">窗口内无拒绝事件</td></tr>'}</tbody>
        </table>
        <h4 style="margin:12px 0 4px;">活动类型时长分布</h4>
        <table class="data-table">
          <thead><tr><th>活动</th><th>次数</th><th>累计时长</th></tr></thead>
          <tbody>${actRows || '<tr><td colspan="3" class="empty-state">无活动记录</td></tr>'}</tbody>
        </table>
      </div>
    `;
  }

  _renderMemoriesSection() {
    const mem = this.memoriesData;
    if (!mem) return '<div class="card"><div class="empty-state">等待加载分层记忆与规划...</div></div>';

    const tiers = ['year', 'month', 'day'];
    const tierNames = { year: '年回顾', month: '月回顾', day: '日回顾' };
    const digestsObj = mem.digests || {};
    const visibleTiers = this.digestTier === 'all' ? tiers : [this.digestTier];

    const digestCards = visibleTiers
      .map((tier) => {
        const list = Array.isArray(digestsObj[tier]) ? digestsObj[tier] : Array.isArray(mem.digests) ? mem.digests.filter((d) => d.tier === tier) : [];
        const visibleList = tier === 'day' ? list.slice(0, this.dayDigestLimit) : list;
        const rows = visibleList
          .map((item) => {
            const cats = Object.entries(item.digests || {})
              .map(([cat, entry]) => {
                const text = typeof entry === 'string' ? entry : entry?.text;
                const cited = Array.isArray(entry?.cited_event_ids) ? entry.cited_event_ids : [];
                const src = Array.isArray(entry?.source_event_ids) ? entry.source_event_ids : [];
                const citedSet = new Set(cited);
                const extraSrc = src.filter((id) => !citedSet.has(id));
                const keyBase = `dig:${tier}:${item.period}:${item.agent_id ?? ''}:${cat}`;
                const chipsHtml = cited.length
                  ? `${this._renderEventChips(cited, '引用 ', INLINE_CHIP_LIMIT, `${keyBase}:cited`)}${extraSrc.length ? this._renderEventChips(extraSrc, '来源 ', 0, `${keyBase}:src`) : ''}`
                  : this._renderEventChips(src, '来源 ', INLINE_CHIP_LIMIT, `${keyBase}:src`);
                return `<div style="margin-top:4px;">
                  <strong>${escapeHtml(cat)}</strong>：${escapeHtml(text || '（空）')}
                  <div>${chipsHtml}</div>
                </div>`;
              })
              .join('');
            const fb = (item.fallback || []).length
              ? `<div style="margin-top:4px;"><span class="badge badge-warn">fallback: ${escapeHtml(item.fallback.join(', '))}</span></div>`
              : '';
            return `<div class="turn-card" style="margin-bottom:6px;">
              <div class="card-header" style="margin-bottom:2px;">
                <span class="card-title">${escapeHtml(tierNames[tier])} · ${escapeHtml(item.period)}</span>
                <span class="mono-meta">agent #${escapeHtml(item.agent_id)}</span>
              </div>
              ${cats}
              ${fb}
            </div>`;
          })
          .join('');
        const moreDayBtn =
          tier === 'day' && list.length > visibleList.length
            ? `<div style="margin:6px 0;"><button type="button" class="mini-btn" data-action="load-more-day-digests">加载更多日回顾 (${visibleList.length} / ${list.length})</button></div>`
            : '';
        return rows ? `${rows}${moreDayBtn}` : `<div class="mono-meta" style="margin-bottom:6px;">${tierNames[tier]}：暂无</div>`;
      })
      .join('');

    const allPlans = Array.isArray(mem.day_plans) ? mem.day_plans : [];
    const visiblePlans = allPlans.slice(0, this.planLimit);
    const planRows = visiblePlans
      .map((p, idx) => `<tr>
          <td class="mono-meta">${escapeHtml(p.plan_date)}${p.is_revision ? ' (修订)' : ''}</td>
          <td class="mono-meta">#${escapeHtml(p.agent_id)}</td>
          <td>${escapeHtml(formatJson(p.goals))}</td>
          <td>${this._renderEventChips(p.source_event_ids, '', INLINE_CHIP_LIMIT, `plan:${idx}`)}</td>
        </tr>`)
      .join('');
    const morePlansBtn =
      allPlans.length > visiblePlans.length
        ? `<div style="margin:6px 0;"><button type="button" class="mini-btn" data-action="load-more-plans">加载更多今日计划 (${visiblePlans.length} / ${allPlans.length})</button></div>`
        : '';

    const allErrands = Array.isArray(mem.errands) ? mem.errands : [];
    const visibleErrands = allErrands.slice(0, this.errandLimit);
    const errandRows = visibleErrands
      .map((e) => `<tr class="clickable" data-action="open-seq" data-seq="${escapeHtml(e.event_seq)}">
          <td class="mono-meta">${escapeHtml(formatTime(e.occurred_at, this.timezone))}</td>
          <td>${escapeHtml(e.name)}</td>
          <td>${escapeHtml(e.kind)}</td>
          <td>${escapeHtml(e.status_text)}</td>
          <td class="mono-meta">#${escapeHtml(e.event_seq)}</td>
        </tr>`)
      .join('');
    const moreErrandsBtn =
      allErrands.length > visibleErrands.length
        ? `<div style="margin:6px 0;"><button type="button" class="mini-btn" data-action="load-more-errands">加载更多个人事务 (${visibleErrands.length} / ${allErrands.length})</button></div>`
        : '';

    const allEpisodes = Array.isArray(mem.episodes) ? mem.episodes : [];
    const visibleEpisodes = allEpisodes.slice(0, this.episodeLimit);
    const episodeRows = visibleEpisodes
      .map((ep, idx) => {
        const rawEp = JSON.stringify(ep.episodes) || '';
        const epPreview = rawEp.length > 360 ? `${rawEp.slice(0, 360)}…` : rawEp;
        return `<div class="turn-card" style="margin-bottom:6px;">
          <div class="card-header" style="margin-bottom:2px;">
            <span class="mono-meta">${escapeHtml(formatTime(ep.occurred_at, this.timezone))} · ${escapeHtml(ep.operation)}</span>
            ${ep.wakeup_id ? `<button type="button" class="mini-btn" data-action="open-wakeup" data-wakeup-id="${escapeHtml(ep.wakeup_id)}">${escapeHtml(ep.wakeup_id)}</button>` : ''}
          </div>
          <pre class="code-pre">${escapeHtml(epPreview)}</pre>
          <div>${this._renderEventChips(ep.verified_event_ids, '核验 ', INLINE_CHIP_LIMIT, `ep:${ep.event_seq ?? idx}`)}</div>
        </div>`;
      })
      .join('');
    const moreEpisodesBtn =
      allEpisodes.length > visibleEpisodes.length
        ? `<div style="margin:6px 0;"><button type="button" class="mini-btn" data-action="load-more-episodes">加载更多记忆更新 (${visibleEpisodes.length} / ${allEpisodes.length})</button></div>`
        : '';

    const memoryMdList = Array.isArray(mem.memory_md)
      ? mem.memory_md
      : Object.entries(mem.memory_md || {}).map(([aid, content]) => ({
          agent_id: aid,
          name: `Agent #${aid}`,
          content,
        }));
    const memoryMdBlocks = memoryMdList
      .map((entry) => {
        const aid = entry?.agent_id ?? '—';
        const label = entry?.name ? `${entry.name} (#${aid})` : `Agent #${aid}`;
        return `<details style="margin-top:6px;"><summary class="mono-meta">${escapeHtml(label)} MEMORY.md</summary><pre class="code-pre">${escapeHtml(entry?.content || '（空）')}</pre></details>`;
      })
      .join('');

    return `
      <div class="card">
        <div class="card-header">
          <span class="card-title">分层记忆与规划演进（年 → 月 → 日回顾 · 今日计划 · 个人事务）</span>
          <div class="sub-nav">
            <button type="button" class="mini-btn ${this.digestTier === 'all' ? 'active' : ''}" data-action="digest-tier" data-tier="all">全部层级</button>
            <button type="button" class="mini-btn ${this.digestTier === 'year' ? 'active' : ''}" data-action="digest-tier" data-tier="year">年回顾</button>
            <button type="button" class="mini-btn ${this.digestTier === 'month' ? 'active' : ''}" data-action="digest-tier" data-tier="month">月回顾</button>
            <button type="button" class="mini-btn ${this.digestTier === 'day' ? 'active' : ''}" data-action="digest-tier" data-tier="day">日回顾</button>
          </div>
        </div>
        ${digestCards}
        <h4 style="margin:10px 0 4px;">今日计划</h4>
        <table class="data-table">
          <thead><tr><th>计划日</th><th>人物</th><th>目标</th><th>来源事件</th></tr></thead>
          <tbody>${planRows || '<tr><td colspan="4" class="empty-state">无今日计划记录</td></tr>'}</tbody>
        </table>
        ${morePlansBtn}
        <h4 style="margin:10px 0 4px;">个人事务生命周期</h4>
        <table class="data-table">
          <thead><tr><th>时刻</th><th>事务名称</th><th>阶段</th><th>状态</th><th>事件</th></tr></thead>
          <tbody>${errandRows || '<tr><td colspan="5" class="empty-state">无个人事务记录</td></tr>'}</tbody>
        </table>
        ${moreErrandsBtn}
        <h4 style="margin:10px 0 4px;">memory_updated 与工作区 MEMORY.md</h4>
        ${episodeRows || '<div class="mono-meta">无 memory_updated 条目</div>'}
        ${moreEpisodesBtn}
        ${memoryMdBlocks}
      </div>
    `;
  }

  _renderCommerceSection() {
    if (!this.commerceData) return '<div class="card"><div class="empty-state">等待加载消费与胃口账本...</div></div>';

    const visibleLedger = this.ledgerItems.slice(0, this.commerceRowLimit);
    const ledgerRows = visibleLedger
      .map((l) => `<tr class="clickable" data-action="open-seq" data-seq="${escapeHtml(l.event_seq)}">
          <td class="mono-meta">${escapeHtml(formatTime(l.occurred_at, this.timezone))}</td>
          <td class="mono-meta">${escapeHtml(l.account)}</td>
          <td>${escapeHtml(l.kind)}</td>
          <td class="mono-meta" style="color:${Number(l.delta_fen) < 0 ? 'var(--danger)' : 'var(--ok)'};">${l.delta_fen > 0 ? '+' : ''}${escapeHtml(formatYuan(l.delta_fen))}</td>
          <td class="mono-meta">${escapeHtml(formatYuan(l.balance_after_fen))}</td>
          <td>${escapeHtml(l.detail_text)}</td>
          <td class="mono-meta">#${escapeHtml(l.event_seq)}</td>
        </tr>`)
      .join('');

    const visibleOrders = this.orderItems.slice(0, this.commerceRowLimit);
    const orderRows = visibleOrders
      .map((o) => `<tr class="clickable" data-action="open-seq" data-seq="${escapeHtml(o.source_event_seq)}">
          <td class="mono-meta">${escapeHtml(o.order_id)}</td>
          <td class="mono-meta">${escapeHtml(o.goods_id)}</td>
          <td>${escapeHtml(o.fulfillment || '—')}</td>
          <td class="mono-meta">${escapeHtml(formatYuan(o.total_price_fen))}</td>
          <td>${escapeHtml(o.quality || '—')}</td>
          <td class="mono-meta">天气+${escapeHtml(o.weather_delay_seconds ?? 0)}s / 晚点${escapeHtml(o.late_by_seconds ?? 0)}s</td>
          <td class="mono-meta">#${escapeHtml(o.source_event_seq)}</td>
        </tr>`)
      .join('');

    const visibleDiet = this.dietItems.slice(0, this.commerceRowLimit);
    const dietRows = visibleDiet
      .map((d) => `<tr class="clickable" data-action="open-seq" data-seq="${escapeHtml(d.event_seq)}">
          <td class="mono-meta">${escapeHtml(formatTime(d.occurred_at, this.timezone))}</td>
          <td>${escapeHtml(d.display_name || d.goods_or_content_id)}</td>
          <td>${escapeHtml(d.store_name || '—')}</td>
          <td>${escapeHtml(d.quality || '—')}</td>
          <td><span class="badge ${d.palate_verdict === 'familiar' ? 'badge-ok' : d.palate_verdict ? 'badge-warn' : 'badge-muted'}">${escapeHtml(PALATE_LABELS[d.palate_verdict] || d.palate_verdict || '—')}</span></td>
          <td class="mono-meta">${escapeHtml(d.applied_delta ?? '—')}</td>
          <td class="mono-meta">#${escapeHtml(d.event_seq)}</td>
        </tr>`)
      .join('');

    const hasHiddenRows =
      this.ledgerItems.length > visibleLedger.length ||
      this.orderItems.length > visibleOrders.length ||
      this.dietItems.length > visibleDiet.length;
    const expandRowsBtn = hasHiddenRows
      ? `<button type="button" class="mini-btn" data-action="expand-commerce-rows">展开更多已载入账本记录</button>`
      : '';

    return `
      <div class="card">
        <div class="card-header">
          <span class="card-title">消费、履约与饮食胃口账本</span>
          <div style="display:flex;gap:6px;align-items:center;">
            ${expandRowsBtn}
            ${this.commerceNextCursor !== null ? `<button type="button" class="mini-btn" data-action="load-more-commerce">加载更多 (${escapeHtml(this.ledgerItems.length)} 条已载入)</button>` : ''}
          </div>
        </div>
        <h4 style="margin:6px 0 4px;">全量账户流水（含准确变动后余额）</h4>
        <table class="data-table">
          <thead><tr><th>时刻</th><th>账户</th><th>类型</th><th>变动</th><th>变动后余额</th><th>明细</th><th>事件</th></tr></thead>
          <tbody>${ledgerRows || '<tr><td colspan="7" class="empty-state">无账户流水</td></tr>'}</tbody>
        </table>
        <h4 style="margin:12px 0 4px;">订单履约与外卖延误</h4>
        <table class="data-table">
          <thead><tr><th>订单号</th><th>商品</th><th>履约</th><th>总价</th><th>品质</th><th>延误</th><th>事件</th></tr></thead>
          <tbody>${orderRows || '<tr><td colspan="7" class="empty-state">无订单记录</td></tr>'}</tbody>
        </table>
        <h4 style="margin:12px 0 4px;">饮食胃口结论时序</h4>
        <table class="data-table">
          <thead><tr><th>时刻</th><th>食品/内容</th><th>门店</th><th>品质</th><th>胃口结论</th><th>放松变动</th><th>事件</th></tr></thead>
          <tbody>${dietRows || '<tr><td colspan="7" class="empty-state">无胃口结论记录</td></tr>'}</tbody>
        </table>
      </div>
    `;
  }

  render() {
    if (!this.rootEl) return;
    this._chipSeq = 0;
    this._chipGroups.clear();
    const navHtml = `
      <div class="sub-nav">
        <button type="button" class="chip-btn ${this.section === 'all' ? 'active' : ''}" data-action="diag-section" data-section="all">全部诊断面板</button>
        <button type="button" class="chip-btn ${this.section === 'memories' ? 'active' : ''}" data-action="diag-section" data-section="memories">分层记忆与规划</button>
        <button type="button" class="chip-btn ${this.section === 'commerce' ? 'active' : ''}" data-action="diag-section" data-section="commerce">消费与胃口账本</button>
        <button type="button" class="chip-btn ${this.section === 'overview' ? 'active' : ''}" data-action="diag-section" data-section="overview">模型成本与拒绝榜</button>
      </div>
    `;
    const parts = [];
    if (this.section === 'all' || this.section === 'memories') parts.push(this._renderMemoriesSection());
    if (this.section === 'all' || this.section === 'commerce') parts.push(this._renderCommerceSection());
    if (this.section === 'all' || this.section === 'overview') parts.push(this._renderOverviewSection());
    const prevScroll = this.rootEl.scrollTop || 0;
    const openSummaries = new Set();
    if (this.rootEl.querySelectorAll) {
      for (const det of this.rootEl.querySelectorAll('details[open]')) {
        const sum = det.querySelector?.('summary');
        if (sum?.textContent) openSummaries.add(sum.textContent);
      }
    }
    this.rootEl.innerHTML = `${navHtml}${parts.join('')}`;
    if (openSummaries.size && this.rootEl.querySelectorAll) {
      for (const det of this.rootEl.querySelectorAll('details')) {
        const sum = det.querySelector?.('summary');
        if (sum?.textContent && openSummaries.has(sum.textContent)) det.open = true;
      }
    }
    this.rootEl.scrollTop = prevScroll;
  }
}

/** @brief 服务端分页事件流与受控只读 SQL 审计视图。 */
export class EventsSqlView {
  constructor(rootEl, callbacks = {}) {
    this.rootEl = rootEl;
    this.callbacks = callbacks;
    this.timezone = callbacks.timezone || 'UTC';
    this.sourceKind = 'run';
    this.typesFilter = '';
    this.queryFilter = '';
    this.events = [];
    this.totalEvents = 0;
    this.nextCursor = null;

    this.sqlText = 'SELECT wakeup_id, agent_id, local_date, occurred_at, turn_count, rejected_count FROM wakeup_sessions ORDER BY occurred_at DESC LIMIT 50';
    this.sqlTarget = 'index';
    this.sqlResult = null;
    this.sqlError = '';

    this._bindEvents();
  }

  setTimezone(timezone) {
    if (timezone) this.timezone = timezone;
  }

  setSourceKind(kind) {
    this.sourceKind = kind || 'run';
    if (this.sourceKind === 'export' && this.sqlTarget === 'run') {
      this.sqlTarget = 'index';
    }
    const sel = this.rootEl?.querySelector?.('[data-role="sql-target"]');
    if (sel) {
      sel.value = this.sqlTarget;
      const runOpt = sel.querySelector?.('option[value="run"]');
      if (runOpt) runOpt.disabled = this.sourceKind === 'export';
      return;
    }
    this.render();
  }

  setEventsPage(data, { append = false } = {}) {
    const items = Array.isArray(data?.items) ? data.items : [];
    this.events = append ? [...this.events, ...items] : items;
    this.totalEvents = Number(data?.total ?? this.events.length);
    this.nextCursor = data?.next_cursor ?? null;
    const tbody = this.rootEl?.querySelector?.('[data-role="events-tbody"]');
    if (tbody) {
      const scrollBox = this.rootEl.querySelector('[data-role="events-scroll"]');
      const prevScroll = scrollBox ? scrollBox.scrollTop : 0;
      tbody.innerHTML = this._renderEventsRowsHtml();
      const totalEl = this.rootEl.querySelector('[data-role="events-total"]');
      if (totalEl) totalEl.textContent = `服务端分页事件流（共 ${this.totalEvents} 条）`;
      const moreEl = this.rootEl.querySelector('[data-role="events-more"]');
      if (moreEl) moreEl.innerHTML = this._renderEventsMoreHtml();
      if (scrollBox) scrollBox.scrollTop = prevScroll;
      return;
    }
    this.render();
  }

  setSqlResult(res) {
    this.sqlResult = res;
    this.sqlError = '';
    const wrap = this.rootEl?.querySelector?.('[data-role="sql-result-wrap"]');
    if (wrap) {
      wrap.innerHTML = this._renderSqlResultHtml();
      return;
    }
    this.render();
  }

  setSqlError(msg) {
    this.sqlError = String(msg || 'SQL query failed');
    const wrap = this.rootEl?.querySelector?.('[data-role="sql-result-wrap"]');
    if (wrap) {
      wrap.innerHTML = this._renderSqlResultHtml();
      return;
    }
    this.render();
  }

  _bindEvents() {
    if (!this.rootEl?.addEventListener) return;
    this.rootEl.addEventListener('click', (ev) => {
      const target = ev.target?.closest ? ev.target.closest('[data-action]') : null;
      if (!target) return;
      const action = target.dataset.action;
      if (action === 'apply-event-filter') {
        const typesEl = this.rootEl.querySelector('[data-role="types-input"]');
        const qEl = this.rootEl.querySelector('[data-role="query-input"]');
        this.typesFilter = typesEl ? typesEl.value.trim() : '';
        this.queryFilter = qEl ? qEl.value.trim() : '';
        if (this.callbacks.onFilterEvents) {
          this.callbacks.onFilterEvents({ types: this.typesFilter, q: this.queryFilter });
        }
      } else if (action === 'load-more-events') {
        if (this.nextCursor !== null && this.callbacks.onLoadMoreEvents) {
          this.callbacks.onLoadMoreEvents({
            types: this.typesFilter,
            q: this.queryFilter,
            cursor: this.nextCursor,
          });
        }
      } else if (action === 'open-event-row') {
        const seq = Number(target.dataset.seq);
        const wid = target.dataset.wakeupId || null;
        if (this.callbacks.onOpenEvent) this.callbacks.onOpenEvent(seq, wid);
      } else if (action === 'run-sql') {
        this._triggerSql();
      } else if (action === 'sql-preset') {
        this.sqlText = target.dataset.sql || this.sqlText;
        const editor = this.rootEl?.querySelector?.('[data-role="sql-editor"]');
        if (editor) editor.value = this.sqlText;
        else this.render();
      } else if (action === 'open-sql-row') {
        const seq = target.dataset.seq ? Number(target.dataset.seq) : null;
        const wid = target.dataset.wakeupId || null;
        if (wid && this.callbacks.onOpenWakeup) this.callbacks.onOpenWakeup(wid);
        else if (Number.isFinite(seq) && this.callbacks.onOpenEvent) this.callbacks.onOpenEvent(seq, wid);
      }
    });

    this.rootEl.addEventListener('change', (ev) => {
      const target = ev.target;
      if (target?.dataset?.role === 'sql-target') {
        this.sqlTarget = target.value;
      }
    });

    this.rootEl.addEventListener('input', (ev) => {
      const target = ev.target;
      if (target?.dataset?.role === 'sql-editor') {
        this.sqlText = target.value;
      }
    });
  }

  _triggerSql() {
    const editor = this.rootEl.querySelector('[data-role="sql-editor"]');
    const sel = this.rootEl.querySelector('[data-role="sql-target"]');
    if (editor) this.sqlText = editor.value;
    if (sel) this.sqlTarget = sel.value;
    if (this.callbacks.onRunSql) {
      this.callbacks.onRunSql({ sql: this.sqlText, target: this.sqlTarget });
    }
  }

  _renderEventsRowsHtml() {
    const rows = this.events
      .map((e) => `<tr class="clickable" data-action="open-event-row" data-seq="${escapeHtml(e.event_seq)}" data-wakeup-id="${escapeHtml(e.wakeup_id || '')}">
          <td class="mono-meta">#${escapeHtml(e.event_seq)}</td>
          <td class="mono-meta">${escapeHtml(formatTime(e.occurred_at, this.timezone))}</td>
          <td>${escapeHtml(e.agent_name || (e.agent_id !== null ? `#${e.agent_id}` : '环境'))}</td>
          <td class="mono-meta">${escapeHtml(e.event_type)}</td>
          <td>${escapeHtml(e.summary_text || '')}</td>
          <td>${e.error_flag ? `<span class="badge badge-danger">${escapeHtml(e.error_flag)}</span>` : ''}</td>
        </tr>`)
      .join('');
    return rows || '<tr><td colspan="6" class="empty-state">无匹配事件</td></tr>';
  }

  _renderEventsMoreHtml() {
    if (this.nextCursor === null) return '';
    return `<div style="margin-top:8px;"><button type="button" class="mini-btn" data-action="load-more-events">加载下一页 (${escapeHtml(this.events.length)} / ${escapeHtml(this.totalEvents)})</button></div>`;
  }

  _renderSqlResultHtml() {
    if (this.sqlError) {
      return `<div class="error-banner" style="margin-top:8px;">${escapeHtml(this.sqlError)}</div>`;
    }
    if (!this.sqlResult) return '';
    const cols = this.sqlResult.columns || [];
    const widCol = cols.indexOf('wakeup_id');
    const seqCol = cols.indexOf('event_seq') !== -1 ? cols.indexOf('event_seq') : cols.indexOf('req_seq');
    const rowsHtml = (this.sqlResult.rows || [])
      .map((row) => {
        const wid = widCol >= 0 ? row[widCol] : '';
        const seq = seqCol >= 0 ? row[seqCol] : '';
        const clickable = wid || seq ? 'clickable' : '';
        const actionAttr = wid || seq ? `data-action="open-sql-row" data-wakeup-id="${escapeHtml(wid || '')}" data-seq="${escapeHtml(seq || '')}"` : '';
        return `<tr class="${clickable}" ${actionAttr}>${row.map((cell) => `<td class="mono-meta">${escapeHtml(cell)}</td>`).join('')}</tr>`;
      })
      .join('');
    return `
      <div class="mono-meta" style="margin:8px 0 4px;">
        返回 ${escapeHtml(this.sqlResult.row_count)} 行 · ${escapeHtml(this.sqlResult.elapsed_ms)} ms · 目标 ${escapeHtml(this.sqlResult.target)}
        ${this.sqlResult.truncated ? ' <span class="badge badge-warn">已截断至 200 行</span>' : ''}
      </div>
      <div style="max-height:280px;overflow:auto;">
        <table class="data-table">
          <thead><tr>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join('')}</tr></thead>
          <tbody>${rowsHtml || `<tr><td colspan="${Math.max(1, cols.length)}" class="empty-state">查询结果为空</td></tr>`}</tbody>
        </table>
      </div>
    `;
  }

  render() {
    if (!this.rootEl) return;
    this.rootEl.innerHTML = `
      <div class="card">
        <div class="card-header">
          <span class="card-title" data-role="events-total">服务端分页事件流（共 ${escapeHtml(this.totalEvents)} 条）</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <input type="text" class="jump-input" data-role="types-input" placeholder="types 逗号分隔" value="${escapeHtml(this.typesFilter)}">
            <input type="text" class="jump-input" data-role="query-input" placeholder="关键词或 #seq" value="${escapeHtml(this.queryFilter)}">
            <button type="button" class="mini-btn" data-action="apply-event-filter">筛选</button>
          </div>
        </div>
        <div data-role="events-scroll" style="max-height:360px;overflow-y:auto;">
          <table class="data-table">
            <thead><tr><th>序号</th><th>时刻</th><th>人物</th><th>事件类型</th><th>摘要</th><th>异常</th></tr></thead>
            <tbody data-role="events-tbody">${this._renderEventsRowsHtml()}</tbody>
          </table>
        </div>
        <div data-role="events-more">${this._renderEventsMoreHtml()}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <span class="card-title">受控只读 SQL 控制台（仅限 SELECT / WITH / EXPLAIN，上限 200 行）</span>
          <div style="display:flex;gap:6px;align-items:center;">
            <select data-role="sql-target" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:3px 8px;">
              <option value="index" ${this.sqlTarget === 'index' ? 'selected' : ''}>观察索引 (index)</option>
              <option value="run" ${this.sqlTarget === 'run' ? 'selected' : ''} ${this.sourceKind === 'export' ? 'disabled' : ''}>源运行库 (run · 只读)</option>
            </select>
            <button type="button" class="chip-btn" data-action="run-sql">执行只读查询</button>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px;">
          <button type="button" class="mini-btn" data-action="sql-preset" data-sql="SELECT wakeup_id, agent_id, local_date, turn_count, rejected_count FROM wakeup_sessions ORDER BY occurred_at DESC LIMIT 50">最近唤醒</button>
          <button type="button" class="mini-btn" data-action="sql-preset" data-sql="SELECT error_code, COUNT(*) AS cnt FROM action_rejections GROUP BY error_code ORDER BY cnt DESC LIMIT 50">拒绝统计</button>
          <button type="button" class="mini-btn" data-action="sql-preset" data-sql="SELECT local_date, call_class, COUNT(*) AS calls, SUM(prompt_tokens) AS in_tok, SUM(cached_tokens) AS cache_tok FROM model_calls GROUP BY local_date, call_class ORDER BY local_date DESC LIMIT 100">日模型开销</button>
          <button type="button" class="mini-btn" data-action="sql-preset" data-sql="SELECT event_seq, event_type, wakeup_id, summary_text FROM event_index ORDER BY event_seq DESC LIMIT 50">最新事件索引</button>
        </div>
        <textarea class="sql-editor" data-role="sql-editor">${escapeHtml(this.sqlText)}</textarea>
        <div data-role="sql-result-wrap">${this._renderSqlResultHtml()}</div>
      </div>
    `;
  }
}
