/** @brief 同步视口的可读活动流水表（ActivityStreamView）：按日分组、完整写法、筛选与因果联动。 */

import { escapeHtml } from './drawer.js';

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

const KIND_BADGE_MAP = Object.freeze({
  sleep: { label: '主 · 睡眠', cls: 'kind-sleep' },
  travel: { label: '主 · 出行', cls: 'kind-travel' },
  interact_main: { label: '主 · 地点', cls: 'kind-interact' },
  interact_side: { label: '副 · 应用', cls: 'kind-interact' },
  purchase: { label: '副 · 购买', cls: 'kind-purchase' },
  search: { label: '副 · 搜索', cls: 'kind-search' },
  assistant: { label: '副 · 助手', cls: 'kind-assistant' },
  rejected: { label: '异常 · 被拒', cls: 'kind-rejected' },
});

const STATUS_LABELS = Object.freeze({
  completed: { text: '已完成', cls: 'badge-ok' },
  cancelled: { text: '结束', cls: 'badge-muted' },
  active: { text: '进行中', cls: 'badge-lod' },
  in_progress: { text: '进行中', cls: 'badge-lod' },
  paused: { text: '已暂停', cls: 'badge-warn' },
  rejected: { text: '被拒绝', cls: 'badge-danger' },
});

const datePartFormatters = new Map();

function getDateParts(ts, timezone = 'UTC') {
  const tz = timezone || 'UTC';
  let fmt = datePartFormatters.get(tz);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      weekday: 'short',
      hourCycle: 'h23',
    });
    datePartFormatters.set(tz, fmt);
  }
  const parts = fmt.formatToParts(new Date(Number(ts) * 1000));
  const out = {};
  for (const p of parts) {
    if (p.type !== 'literal') out[p.type] = p.value;
  }
  const hour = out.hour === '24' ? '00' : out.hour;
  const weekdayMap = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  const wk = WEEKDAYS[weekdayMap[out.weekday] ?? 0] || '';
  return {
    dayKey: `${out.year}-${out.month}-${out.day}`,
    dayLabel: `${out.year}-${out.month}-${out.day} ${wk}`,
    hm: `${hour}:${out.minute}`,
    hms: `${hour}:${out.minute}:${out.second}`,
    sec: Number(out.second || 0),
  };
}

/** @brief 将秒数格式化为简洁易读的中文时长。 */
export function formatDurationZh(seconds) {
  const sec = Math.round(Number(seconds || 0));
  if (!Number.isFinite(sec) || sec <= 0) return '—';
  if (sec < 60) return `${sec} 秒`;
  const mins = Math.round(sec / 60);
  const hours = Math.floor(mins / 60);
  const rest = mins % 60;
  if (hours > 0 && rest > 0) return `${hours} 小时 ${rest} 分钟`;
  if (hours > 0) return `${hours} 小时`;
  return `${rest} 分钟`;
}

function formatRowInterval(row, timezone) {
  if (!Number.isFinite(Number(row.started_at))) return '—';
  const s = getDateParts(row.started_at, timezone);
  if (row.row_kind === 'rejection' || !Number.isFinite(Number(row.ended_at)) || row.ended_at <= row.started_at) {
    return s.hms;
  }
  const e = getDateParts(row.ended_at, timezone);
  const showSeconds = Number(row.duration_seconds) < 60;
  const startTxt = showSeconds ? s.hms : s.hm;
  const endTxt = showSeconds ? e.hms : e.hm;
  const crossDay = e.dayKey !== s.dayKey ? `${e.dayKey.slice(5)} ` : '';
  return `${startTxt} – ${crossDay}${endTxt}`;
}

function kindBadgeForRow(row) {
  if (row.kind === 'interact') {
    return row.slot === 'main' ? KIND_BADGE_MAP.interact_main : KIND_BADGE_MAP.interact_side;
  }
  return KIND_BADGE_MAP[row.kind] || { label: `${row.slot === 'main' ? '主' : '副'} · ${row.kind || ''}`, cls: 'kind-other' };
}

function statusBadgeForRow(row) {
  if (row.status === 'cancelled' && row.kind === 'interact' && row.slot === 'side') {
    return { text: '结束使用', cls: 'badge-muted' };
  }
  return STATUS_LABELS[row.status] || { text: row.status || '—', cls: 'badge-muted' };
}

function formatYuan(fen) {
  if (!Number.isFinite(Number(fen)) || Number(fen) <= 0) return '';
  return `¥${(Number(fen) / 100).toFixed(2)}`;
}

/** @brief 与共享视口联动的活动流水表组件，支持按日分组、筛选、分页与因果抽屉联动。 */
export class ActivityStreamView {
  constructor(rootEl, callbacks = {}) {
    this.rootEl = rootEl;
    this.callbacks = callbacks;
    this.timezone = callbacks.timezone || 'UTC';
    this.slotFilter = '';
    this.queryFilter = '';
    this.includeRejected = true;
    this.items = [];
    this.total = 0;
    this.nextCursor = null;
    this.selectedId = null;
    this._queryTimer = null;
    this._rowMap = new Map();

    this._bindEvents();
  }

  destroy() {
    if (this._queryTimer) {
      clearTimeout(this._queryTimer);
      this._queryTimer = null;
    }
  }

  setTimezone(timezone) {
    if (timezone) this.timezone = timezone;
  }

  setSelectedId(id) {
    if (this.selectedId === id) return;
    this.selectedId = id || null;
    const tbody = this.rootEl?.querySelector?.('[data-role="stream-tbody"]');
    if (tbody?.querySelectorAll) {
      for (const tr of tbody.querySelectorAll('tr[data-row-id]')) {
        tr.classList?.toggle('selected', tr.dataset.rowId === this.selectedId);
      }
      return;
    }
    this.render();
  }

  setPage(data, { append = false } = {}) {
    const incoming = Array.isArray(data?.items) ? data.items : [];
    this.items = append ? [...this.items, ...incoming] : incoming;
    this.total = Number(data?.total ?? this.items.length);
    this.nextCursor = data?.next_cursor ?? null;
    this._rowMap.clear();
    for (const row of this.items) this._rowMap.set(row.id, row);

    const tbody = this.rootEl?.querySelector?.('[data-role="stream-tbody"]');
    if (tbody) {
      const scrollBox = this.rootEl.querySelector?.('[data-role="stream-scroll"]');
      const prevScroll = append && scrollBox ? scrollBox.scrollTop : 0;
      tbody.innerHTML = this._renderRowsHtml();
      const totalEl = this.rootEl.querySelector?.('[data-role="stream-total"]');
      if (totalEl) totalEl.textContent = `当前视口共 ${this.total} 条流水`;
      const moreEl = this.rootEl.querySelector?.('[data-role="stream-more"]');
      if (moreEl) moreEl.innerHTML = this._renderMoreHtml();
      if (scrollBox) scrollBox.scrollTop = prevScroll;
      return;
    }
    this.render();
  }

  _emitFilterChange() {
    if (this.callbacks.onFilterChange) {
      this.callbacks.onFilterChange({
        slot: this.slotFilter,
        q: this.queryFilter,
        includeRejected: this.includeRejected,
      });
    }
  }

  _bindEvents() {
    if (!this.rootEl?.addEventListener) return;
    this.rootEl.addEventListener('click', (ev) => {
      const target = ev.target?.closest ? ev.target.closest('[data-action]') : null;
      if (!target) return;
      const action = target.dataset.action;
      if (action === 'stream-slot') {
        this.slotFilter = target.dataset.slot || '';
        if (this.slotFilter === 'rejected') this.includeRejected = true;
        this.render();
        this._emitFilterChange();
      } else if (action === 'focus-stream-row') {
        ev.stopPropagation?.();
        const row = this._rowMap.get(target.dataset.rowId);
        if (row && this.callbacks.onFocusRow) this.callbacks.onFocusRow(row);
      } else if (action === 'select-stream-row') {
        const row = this._rowMap.get(target.dataset.rowId);
        if (!row) return;
        this.setSelectedId(row.id);
        if (this.callbacks.onSelectRow) this.callbacks.onSelectRow(row);
      } else if (action === 'load-more-stream') {
        if (this.nextCursor !== null && this.callbacks.onLoadMore) {
          this.callbacks.onLoadMore({
            slot: this.slotFilter,
            q: this.queryFilter,
            includeRejected: this.includeRejected,
            cursor: this.nextCursor,
          });
        }
      }
    });

    this.rootEl.addEventListener('change', (ev) => {
      const target = ev.target;
      if (target?.dataset?.role === 'stream-include-rejected') {
        this.includeRejected = Boolean(target.checked);
        if (!this.includeRejected && this.slotFilter === 'rejected') {
          this.slotFilter = '';
        }
        this._emitFilterChange();
      }
    });

    this.rootEl.addEventListener('input', (ev) => {
      const target = ev.target;
      if (target?.dataset?.role !== 'stream-query') return;
      this.queryFilter = String(target.value || '').trim();
      if (this._queryTimer) clearTimeout(this._queryTimer);
      this._queryTimer = setTimeout(() => {
        this._queryTimer = null;
        this._emitFilterChange();
      }, 150);
    });
  }

  _renderRowsHtml() {
    if (!this.items.length) {
      return '<tr><td colspan="7" class="empty-state">当前时间窗口与筛选条件下无活动流水。</td></tr>';
    }
    const htmlParts = [];
    let lastDay = null;
    for (const row of this.items) {
      const parts = Number.isFinite(Number(row.started_at)) ? getDateParts(row.started_at, this.timezone) : null;
      if (parts && parts.dayKey !== lastDay) {
        lastDay = parts.dayKey;
        htmlParts.push(`<tr class="stream-date-row"><td colspan="7">${escapeHtml(parts.dayLabel)}</td></tr>`);
      }
      const badge = kindBadgeForRow(row);
      const stBadge = statusBadgeForRow(row);
      const isSelected = row.id === this.selectedId;
      const isRejected = row.row_kind === 'rejection';
      const cuNote =
        row.continuous_mark && row.continuous_mark !== '—'
          ? `<span class="badge badge-lod" style="margin-left:6px;">连续使用 · ${escapeHtml(row.continuous_mark)}</span>`
          : '';
      const spentTxt = formatYuan(row.spent_fen);
      const spentNote = spentTxt ? `<span class="badge badge-warn" style="margin-left:6px;">${escapeHtml(spentTxt)}</span>` : '';
      const fixNote = isRejected && row.fix ? `<div class="mono-meta" style="margin-top:3px;">建议：${escapeHtml(row.fix)}</div>` : '';
      const focusBtn =
        !isRejected
          ? `<button type="button" class="mini-btn stream-focus-btn" data-action="focus-stream-row" data-row-id="${escapeHtml(row.id)}" title="时间轴聚焦到此活动">聚焦</button>`
          : '';

      htmlParts.push(
        `<tr class="clickable stream-row ${isSelected ? 'selected' : ''} ${isRejected ? 'stream-row-rejected' : ''}" data-action="select-stream-row" data-row-id="${escapeHtml(row.id)}">
          <td class="mono-meta stream-col-time">${escapeHtml(formatRowInterval(row, this.timezone))}</td>
          <td class="mono-meta stream-col-dur">${escapeHtml(formatDurationZh(row.duration_seconds))}</td>
          <td class="stream-col-agent"><i class="agent-dot" style="background:${escapeHtml(row.agent_color || '#58a6ff')}"></i><span>${escapeHtml(row.agent_name || `#${row.agent_id}`)}</span></td>
          <td class="stream-col-kind"><span class="stream-kind-pill ${badge.cls}">${escapeHtml(badge.label)}</span></td>
          <td class="stream-col-loc">${escapeHtml(row.location_name || '—')}</td>
          <td class="stream-col-label"><span>${escapeHtml(row.label || '—')}</span>${spentNote}${cuNote}${fixNote}</td>
          <td class="stream-col-status"><span class="badge ${stBadge.cls}">${escapeHtml(stBadge.text)}</span>${focusBtn}</td>
        </tr>`,
      );
    }
    return htmlParts.join('');
  }

  _renderMoreHtml() {
    if (this.nextCursor === null) return '';
    return `<div class="stream-more-bar"><button type="button" class="mini-btn" data-action="load-more-stream">加载更多流水 (${escapeHtml(this.items.length)} / ${escapeHtml(this.total)})</button></div>`;
  }

  render() {
    if (!this.rootEl) return;
    const slotBtn = (val, text) =>
      `<button type="button" class="mini-btn ${this.slotFilter === val ? 'active' : ''}" data-action="stream-slot" data-slot="${val}">${text}</button>`;
    this.rootEl.innerHTML = `
      <div class="stream-toolbar">
        <div class="stream-toolbar-group">
          <span class="stream-title">活动流水</span>
          <div class="stream-slot-group">
            ${slotBtn('', '全部')}
            ${slotBtn('main', '主槽位')}
            ${slotBtn('side', '副槽位')}
            ${slotBtn('rejected', '被拒动作')}
          </div>
          <label class="sync-toggle">
            <input type="checkbox" data-role="stream-include-rejected" ${this.includeRejected ? 'checked' : ''}>
            <span>含被拒</span>
          </label>
        </div>
        <div class="stream-toolbar-group">
          <input type="text" class="jump-input stream-search-input" data-role="stream-query" placeholder="筛选活动 / 地点 / 应用 / 商品" value="${escapeHtml(this.queryFilter)}" autocomplete="off">
          <span class="mono-meta" data-role="stream-total">当前视口共 ${escapeHtml(this.total)} 条流水</span>
        </div>
      </div>
      <div class="stream-scroll" data-role="stream-scroll">
        <table class="data-table stream-table">
          <thead>
            <tr>
              <th>起止时间</th>
              <th>时长</th>
              <th>人物</th>
              <th>类型</th>
              <th>地点</th>
              <th>活动流水详情</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody data-role="stream-tbody">${this._renderRowsHtml()}</tbody>
        </table>
        <div data-role="stream-more">${this._renderMoreHtml()}</div>
      </div>
    `;
  }
}
