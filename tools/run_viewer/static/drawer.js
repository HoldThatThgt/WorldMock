/** @brief 右侧常驻唤醒检查抽屉：当刻处境与工具层.gate、日会话增量流、内嵌子会话 Fact Guard 及七层审计。 */

const DIFF_STATUS_LABELS = Object.freeze({
  unchanged: '未变',
  changed: '变化',
  added: '新增',
  removed: '退出',
});

/** @brief HTML 转义，防止日志或用户输入注入标记。 */
export function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

const drawerTimeFormatters = new Map();

function formatTime(ts, timezone = 'UTC') {
  if (!Number.isFinite(Number(ts))) return '—';
  try {
    const tz = timezone || 'UTC';
    let fmt = drawerTimeFormatters.get(tz);
    if (!fmt) {
      fmt = new Intl.DateTimeFormat('zh-CN', {
        timeZone: tz,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hourCycle: 'h23',
      });
      drawerTimeFormatters.set(tz, fmt);
    }
    return fmt.format(new Date(Number(ts) * 1000));
  } catch {
    return String(ts);
  }
}

function formatJson(value) {
  if (value === undefined || value === null) return 'null';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function formatYuan(fen) {
  if (!Number.isFinite(Number(fen))) return '—';
  return `${(Number(fen) / 100).toFixed(2)} 元`;
}

/** @brief 格式化工具层.gate 五项顶层门禁指示灯。 */
export function formatGatePills(gate) {
  const g = gate && typeof gate === 'object' ? gate : {};
  const pending = Array.isArray(g.pending_conclusions) ? g.pending_conclusions : [];
  return [
    {
      key: 'main_slot_busy',
      label: '主槽位',
      active: Boolean(g.main_slot_busy),
      text: g.main_slot_busy ? '占用' : '空闲',
    },
    {
      key: 'side_slot_busy',
      label: '副槽位',
      active: Boolean(g.side_slot_busy),
      text: g.side_slot_busy ? '占用' : '空闲',
    },
    {
      key: 'sleeping',
      label: '睡眠中',
      active: Boolean(g.sleeping),
      text: g.sleeping ? '是' : '否',
    },
    {
      key: 'in_transit',
      label: '在途',
      active: Boolean(g.in_transit),
      text: g.in_transit ? '是' : '否',
    },
    {
      key: 'pending_conclusions',
      label: '待收尾',
      active: pending.length > 0,
      text: pending.length > 0 ? `${pending.length} 项` : '无',
      items: pending,
    },
  ];
}

/** @brief 根据唤醒载荷生成抽屉子标签元数据。 */
export function buildDrawerTabs(wakeupPayload) {
  const turns = Array.isArray(wakeupPayload?.turns) ? wakeupPayload.turns : [];
  const fullAudit = Array.isArray(wakeupPayload?.full_audit) ? wakeupPayload.full_audit : null;
  return [
    { id: 'delta', label: '日会话增量流', count: turns.length },
    {
      id: 'audit',
      label: '完整七层与对照',
      loaded: Boolean(fullAudit && fullAudit.length > 0),
      count: fullAudit ? fullAudit.length : 0,
    },
    { id: 'raw', label: '原始 JSON' },
  ];
}

/** @brief 右侧唤醒与事件检查抽屉组件。 */
export class InspectorDrawer {
  constructor(rootEl, callbacks = {}) {
    this.rootEl = rootEl;
    this.callbacks = callbacks;
    this.timezone = callbacks.timezone || 'UTC';
    this.mode = 'empty'; // 'empty' | 'wakeup' | 'event' | 'loading' | 'error'
    this.wakeupPayload = null;
    this.eventPayload = null;
    this.errorText = '';
    this.activeTab = 'delta';
    this.onlyAnomalies = false;
    this.includeFullAudit = Boolean(callbacks.includeFullAudit);
    this.selectedAuditTurn = 0;
    this.selectedBlockId = null;
    this.selectedDrillIdx = '';
    this.selectedDiffBlockId = null;
    this._expandedPres = new Set();

    this._bindDelegatedEvents();
  }

  setTimezone(timezone) {
    if (timezone) this.timezone = timezone;
  }

  setOnlyAnomalies(flag) {
    this.onlyAnomalies = Boolean(flag);
    this.render();
  }

  setIncludeFullAudit(flag) {
    this.includeFullAudit = Boolean(flag);
    this.render();
  }

  setLoading(label = '正在按需水合因果现场...') {
    this.mode = 'loading';
    this.loadingLabel = label;
    this.render();
  }

  setError(message) {
    this.mode = 'error';
    this.errorText = String(message || 'Load failed');
    this.render();
  }

  setWakeup(payload, { preserveTab = false } = {}) {
    this.mode = 'wakeup';
    this.wakeupPayload = payload;
    this.eventPayload = null;
    if (!preserveTab) {
      this.activeTab = payload?.full_audit ? 'audit' : 'delta';
    }
    this.selectedAuditTurn = 0;
    const firstBlock = payload?.full_audit?.[0]?.blocks?.[0]?.id || null;
    this.selectedBlockId = firstBlock;
    this.selectedDrillIdx = '';
    this.selectedDiffBlockId = payload?.full_audit?.[0]?.diff?.[0]?.id || null;
    this._expandedPres.clear();
    this.render();
  }

  setEventDetail(payload) {
    this.mode = 'event';
    this.eventPayload = payload;
    this._expandedPres.clear();
    this.render();
  }

  _renderBoundedPre(rawText, preKey, { style = '', limit = 32000 } = {}) {
    const text = String(rawText ?? '');
    const styleAttr = style ? ` style="${style}"` : '';
    if (text.length <= limit || this._expandedPres.has(preKey)) {
      return `<pre class="code-pre"${styleAttr}>${escapeHtml(text)}</pre>`;
    }
    return `<pre class="code-pre"${styleAttr}>${escapeHtml(text.slice(0, limit))}\n…（已折叠其余 ${text.length - limit} 字符，避免大文本卡顿）</pre>
      <div style="margin-top:4px;"><button type="button" class="mini-btn" data-action="expand-pre" data-pre-key="${escapeHtml(preKey)}">展开完整内容（共 ${text.length} 字符）</button></div>`;
  }

  _bindDelegatedEvents() {
    if (!this.rootEl?.addEventListener) return;
    this.rootEl.addEventListener('click', (ev) => {
      const target = ev.target?.closest ? ev.target.closest('[data-action]') : null;
      if (!target) return;
      const action = target.dataset.action;
      if (action === 'nav-wakeup') {
        const wid = target.dataset.wakeupId;
        if (wid && this.callbacks.onNavigateWakeup) this.callbacks.onNavigateWakeup(wid);
      } else if (action === 'switch-tab') {
        const tabId = target.dataset.tab;
        this.activeTab = tabId;
        if ((tabId === 'audit' || tabId === 'raw') && !this.wakeupPayload?.full_audit && this.callbacks.onRequestFullAudit) {
          this.callbacks.onRequestFullAudit(this.wakeupPayload?.wakeup?.wakeup_id);
        }
        this.render();
      } else if (action === 'load-full-audit') {
        if (this.callbacks.onRequestFullAudit) {
          this.callbacks.onRequestFullAudit(this.wakeupPayload?.wakeup?.wakeup_id);
        }
      } else if (action === 'select-audit-turn') {
        this.selectedAuditTurn = Number(target.dataset.turnIdx || 0);
        const turnAudit = this.wakeupPayload?.full_audit?.[this.selectedAuditTurn];
        this.selectedBlockId = turnAudit?.blocks?.[0]?.id || null;
        this.selectedDrillIdx = '';
        this.selectedDiffBlockId = turnAudit?.diff?.[0]?.id || null;
        this.render();
      } else if (action === 'select-block') {
        this.selectedBlockId = target.dataset.blockId || null;
        this.selectedDrillIdx = '';
        this.render();
      } else if (action === 'select-diff-block') {
        this.selectedDiffBlockId = target.dataset.blockId || null;
        this.render();
      } else if (action === 'expand-pre') {
        const key = target.dataset.preKey;
        if (key) {
          this._expandedPres.add(key);
          this.render();
        }
      } else if (action === 'open-event-seq') {
        const seq = Number(target.dataset.seq);
        if (Number.isFinite(seq) && this.callbacks.onSelectEvent) {
          this.callbacks.onSelectEvent(seq);
        }
      }
    });

    this.rootEl.addEventListener('change', (ev) => {
      const target = ev.target;
      if (!target?.dataset) return;
      if (target.dataset.action === 'toggle-only-anomalies') {
        this.onlyAnomalies = Boolean(target.checked);
        if (this.callbacks.onToggleAnomalies) this.callbacks.onToggleAnomalies(this.onlyAnomalies);
      } else if (target.dataset.action === 'toggle-include-full') {
        this.includeFullAudit = Boolean(target.checked);
        if (this.callbacks.onToggleIncludeFull) this.callbacks.onToggleIncludeFull(this.includeFullAudit);
      } else if (target.dataset.action === 'select-drill-item') {
        this.selectedDrillIdx = target.value;
        this.render();
      }
    });
  }

  _renderWakeupHeader(wk) {
    const reasons = (wk.wake_reasons || []).map((r) => `<span class="badge badge-muted">${escapeHtml(r)}</span>`).join(' ');
    const reminded = (wk.reminded_errands || [])
      .map((e) => `<span class="badge badge-warn">提醒事务: ${escapeHtml(typeof e === 'string' ? e : e.name || formatJson(e))}</span>`)
      .join(' ');
    return `
      <div class="card">
        <div class="card-header">
          <div>
            <span class="card-title">${escapeHtml(wk.agent_name || `Agent #${wk.agent_id}`)}</span>
            <span class="mono-meta"> · ${escapeHtml(wk.wakeup_id)}</span>
          </div>
          <div style="display:flex;gap:10px;align-items:center;">
            <label class="sync-toggle">
              <input type="checkbox" data-action="toggle-include-full" ${this.includeFullAudit ? 'checked' : ''}>
              <span>默认完整七层</span>
            </label>
            <label class="sync-toggle">
              <input type="checkbox" data-action="toggle-only-anomalies" ${this.onlyAnomalies ? 'checked' : ''}>
              <span>仅异常唤醒</span>
            </label>
          </div>
        </div>
        <div class="mono-meta" style="margin-bottom:8px;">
          ${escapeHtml(wk.local_date || '')} · ${escapeHtml(formatTime(wk.occurred_at, this.timezone))}
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px;">
          ${reasons || '<span class="badge badge-muted">常规唤醒</span>'}
          ${reminded}
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          <button type="button" class="mini-btn" data-action="nav-wakeup" data-wakeup-id="${escapeHtml(wk.prev_wakeup_id || '')}" ${wk.prev_wakeup_id ? '' : 'disabled'}>‹ 上一条</button>
          <button type="button" class="mini-btn" data-action="nav-wakeup" data-wakeup-id="${escapeHtml(wk.next_wakeup_id || '')}" ${wk.next_wakeup_id ? '' : 'disabled'}>下一条 ›</button>
          <button type="button" class="mini-btn" data-action="nav-wakeup" data-wakeup-id="${escapeHtml(wk.prev_anomaly_wakeup_id || '')}" ${wk.prev_anomaly_wakeup_id ? '' : 'disabled'}>« 上个异常</button>
          <button type="button" class="mini-btn" data-action="nav-wakeup" data-wakeup-id="${escapeHtml(wk.next_anomaly_wakeup_id || '')}" ${wk.next_anomaly_wakeup_id ? '' : 'disabled'}>下个异常 »</button>
        </div>
      </div>
    `;
  }

  _renderSituation(sit, compaction) {
    if (!sit) return '';
    const pills = formatGatePills(sit.gate)
      .map((p) => `<span class="gate-pill ${p.active ? 'active' : 'clear'}" title="${escapeHtml((p.items || []).join(', '))}">${escapeHtml(p.label)}: ${escapeHtml(p.text)}</span>`)
      .join('');
    const bv = sit.body_values || {};
    const bl = sit.body_levels || {};
    const compactionHtml = compaction?.compacted
      ? `<div class="card" style="border-color:rgba(210,168,255,0.5);">
           <div class="card-header">
             <span class="card-title" style="color:var(--purple);">日内 Compaction 触发</span>
             <span class="mono-meta">through #${escapeHtml(compaction.compacted_through_seq)}</span>
           </div>
           <div class="mono-meta">${escapeHtml(compaction.before_tokens)} → ${escapeHtml(compaction.after_tokens)} tokens · 折叠 ${escapeHtml(compaction.folded_groups)} 组 / 保留尾 ${escapeHtml(compaction.kept_tail_groups)} 组</div>
           ${compaction.fold_summary ? `<details style="margin-top:6px;"><summary>折叠摘要</summary><pre class="code-pre">${escapeHtml(formatJson(compaction.fold_summary))}</pre></details>` : ''}
         </div>`
      : '';

    const activeCount = (sit.active_activities || []).length;
    const pausedCount = (sit.paused_activities || []).length;
    const errandCount = (sit.errands || []).length;
    const orderCount = (sit.orders || []).length;

    return `
      <div class="card">
        <div class="card-header">
          <span class="card-title">当刻客观处境</span>
          <span class="mono-meta">${escapeHtml(sit.location_name || '—')} (${escapeHtml(sit.session_kind || '—')})${sit.weather ? ` · ${escapeHtml(sit.weather)}` : ''}</span>
        </div>
        <div class="kv-grid">
          <div class="kv-item"><div class="kv-label">余额</div><div class="kv-value">${escapeHtml(formatYuan(sit.balance_fen))}</div></div>
          <div class="kv-item"><div class="kv-label">能量</div><div class="kv-value">${escapeHtml(bv.energy_kcal ?? '—')} (${escapeHtml(bl.energy_level ?? bl.energy ?? '—')})</div></div>
          <div class="kv-item"><div class="kv-label">睡眠债</div><div class="kv-value">${escapeHtml(bv.sleep_deficit_hours ?? '—')}h (${escapeHtml(bl.sleep_level ?? bl.sleep ?? '—')})</div></div>
          <div class="kv-item"><div class="kv-label">放松/社交需</div><div class="kv-value">${escapeHtml(bv.relaxation_need ?? '—')} / ${escapeHtml(bv.social_need ?? '—')}</div></div>
        </div>
        <div style="margin-top:8px;">
          <div class="kv-label">工具层门禁 (工具层.gate)</div>
          <div class="gate-grid">${pills}</div>
        </div>
        <details style="margin-top:8px;">
          <summary class="mono-meta">活动与待办摘要 (进行 ${activeCount} · 暂停 ${pausedCount} · 事务 ${errandCount} · 在途订单 ${orderCount})</summary>
          <pre class="code-pre" style="margin-top:6px;">${escapeHtml(formatJson({
            active_activities: sit.active_activities,
            paused_activities: sit.paused_activities,
            errands: sit.errands,
            orders: sit.orders,
            day_plan: sit.day_plan,
          }))}</pre>
        </details>
      </div>
      ${compactionHtml}
    `;
  }

  _renderSubSession(sub) {
    const titleMap = {
      assistant_session: '个人助手子会话',
      search_session: '搜索子会话',
      content_filter: '内容过滤重抽',
    };
    const title = titleMap[sub.kind] || '搜索子会话';
    const turnsHtml = (sub.turns || [])
      .map((st) => {
        const callsHtml = (st.tool_calls || [])
          .map((c) => `<div class="tool-call-card" style="margin-top:4px;">
              <div><strong>${escapeHtml(c.name || c.function?.name || 'tool')}</strong></div>
              <pre class="code-pre">${escapeHtml(formatJson(c.arguments ?? c.function?.arguments))}</pre>
              ${c.tool_response !== undefined ? `<details><summary class="mono-meta">检索返回值</summary><pre class="code-pre">${escapeHtml(formatJson(c.tool_response))}</pre></details>` : ''}
            </div>`)
          .join('');
        return `<div style="margin-top:6px;padding-top:6px;border-top:1px dashed var(--border);">
          <div class="mono-meta">子轮 ${escapeHtml(st.turn_index)} · req #${escapeHtml(st.req_seq)} / resp #${escapeHtml(st.resp_seq)}</div>
          ${st.reasoning_content ? `<div class="reasoning-box" style="margin-top:4px;">${escapeHtml(st.reasoning_content)}</div>` : ''}
          ${callsHtml}
        </div>`;
      })
      .join('');

    const fg = sub.fact_guard_result;
    const fgHtml = fg
      ? `<div class="fact-guard-card">
           <div class="card-header" style="margin-bottom:4px;">
             <span class="card-title">Fact Guard 核验卡片</span>
             <span class="badge ${fg.state === 'finished' ? 'badge-ok' : 'badge-warn'}">${escapeHtml(fg.state || 'unknown')}</span>
           </div>
           ${fg.summary_or_reply ? `<div>${escapeHtml(fg.summary_or_reply)}</div>` : ''}
           ${fg.goods_rows?.length ? `<details style="margin-top:4px;"><summary class="mono-meta">核验商品报价 (${fg.goods_rows.length})</summary><pre class="code-pre">${escapeHtml(formatJson(fg.goods_rows))}</pre></details>` : ''}
           ${fg.place_rows?.length ? `<details style="margin-top:4px;"><summary class="mono-meta">核验门店地点 (${fg.place_rows.length})</summary><pre class="code-pre">${escapeHtml(formatJson(fg.place_rows))}</pre></details>` : ''}
         </div>`
      : '';

    return `<details class="sub-session-card" open>
      <summary><strong>${title}</strong> · ${escapeHtml(sub.app_name || sub.activity_id || '')} · 第 ${escapeHtml(sub.thread_turn ?? 1)} 轮${sub.new_chat ? ' (新对话)' : ''}</summary>
      <div class="mono-meta" style="margin-top:4px;">提问/查询：${escapeHtml(sub.query_or_prompt || '—')}</div>
      ${turnsHtml}
      ${fgHtml}
    </details>`;
  }

  _renderDeltaStream(payload) {
    const boundaries = Array.isArray(payload.incoming_boundary) ? payload.incoming_boundary : [];
    const boundaryHtml = boundaries.length
      ? `<div class="card">
           <div class="card-header"><span class="card-title">入站边界与 role=tool 差量 (${boundaries.length})</span></div>
           ${boundaries
             .map((b) => `<details style="margin-bottom:6px;">
                 <summary class="mono-meta">tool_call_id: ${escapeHtml(b.tool_call_id || '—')}</summary>
                 <pre class="code-pre" style="margin-top:4px;">${escapeHtml(formatJson({ boundary: b.boundary, changes: b.changes, result: b.result }))}</pre>
               </details>`)
             .join('')}
         </div>`
      : '';

    const turns = Array.isArray(payload.turns) ? payload.turns : [];
    const turnsHtml = turns.length
      ? turns
          .map((turn) => {
            const usage = turn.usage || {};
            const callsHtml = (turn.tool_calls || [])
              .map((tc) => {
                const outcome = tc.action_outcome || {};
                const isRejected = outcome.status === 'rejected' || Boolean(outcome.error_code);
                const statusBadge = outcome.status
                  ? `<span class="badge ${isRejected ? 'badge-danger' : 'badge-ok'}">${escapeHtml(outcome.status)}</span>`
                  : '';
                return `<div class="tool-call-card ${isRejected ? 'rejected' : ''}">
                  <div class="card-header" style="margin-bottom:4px;">
                    <strong>${escapeHtml(tc.name || 'tool')}</strong>
                    <span>${statusBadge}</span>
                  </div>
                  <pre class="code-pre">${escapeHtml(formatJson(tc.arguments))}</pre>
                  ${isRejected ? `<div style="margin-top:6px;color:#ffb3ae;">
                      <strong>拒绝码：</strong>${escapeHtml(outcome.error_code || 'REJECTED')} · ${escapeHtml(outcome.reason || '')}
                      ${outcome.fix ? `<div class="mono-meta">建议修复：${escapeHtml(outcome.fix)}</div>` : ''}
                    </div>` : ''}
                  ${outcome.self_note ? `<div style="margin-top:4px;"><span class="badge badge-warn">自述 · 未经核验</span> ${escapeHtml(outcome.self_note)}</div>` : ''}
                  ${tc.tool_response !== undefined && tc.tool_response !== null ? `<details style="margin-top:4px;"><summary class="mono-meta">沙盒即时回执</summary><pre class="code-pre">${escapeHtml(formatJson(tc.tool_response))}</pre></details>` : ''}
                </div>`;
              })
              .join('');

            const subsHtml = (turn.sub_sessions || []).map((s) => this._renderSubSession(s)).join('');
            return `<div class="turn-card">
              <div class="card-header" style="margin-bottom:0;">
                <span class="card-title">第 ${escapeHtml(turn.turn_index)} 轮 · ${escapeHtml(turn.call_class || '')}</span>
                <span class="mono-meta">req #${escapeHtml(turn.req_seq)} / resp #${escapeHtml(turn.resp_seq ?? '—')} · ${escapeHtml(turn.model || '')}</span>
              </div>
              <div class="mono-meta">tokens: in ${escapeHtml(usage.prompt_tokens ?? '—')} (cached ${escapeHtml(usage.cached_tokens ?? usage.prompt_cache_hit_tokens ?? '—')}) · out ${escapeHtml(usage.completion_tokens ?? '—')}</div>
              ${turn.reasoning_content ? `<div class="reasoning-box">${escapeHtml(turn.reasoning_content)}</div>` : ''}
              ${turn.assistant_content ? `<pre class="code-pre">${escapeHtml(turn.assistant_content)}</pre>` : ''}
              ${callsHtml}
              ${subsHtml}
            </div>`;
          })
          .join('')
      : '<div class="empty-state">本次唤醒无模型推理轮次。</div>';

    return `${boundaryHtml}${turnsHtml}`;
  }

  _renderFullAudit(payload) {
    const audits = Array.isArray(payload.full_audit) ? payload.full_audit : null;
    if (!audits) {
      return `<div class="card">
        <div class="empty-state">尚未水合完整七层请求与前后对照。</div>
        <div style="text-align:center;">
          <button type="button" class="chip-btn" data-action="load-full-audit">水合完整七层与对照 (include_full=1)</button>
        </div>
      </div>`;
    }
    if (!audits.length) return '<div class="empty-state">无可用完整七层审计记录。</div>';

    const idx = Math.min(this.selectedAuditTurn, audits.length - 1);
    const cur = audits[idx];
    const turnButtons = audits
      .map((a, i) => `<button type="button" class="mini-btn ${i === idx ? 'active' : ''}" data-action="select-audit-turn" data-turn-idx="${i}">轮 ${escapeHtml(a.turn_index)} (${escapeHtml(a.stage_label || a.stage)}) #${escapeHtml(a.req_seq)}</button>`)
      .join(' ');

    const blocks = Array.isArray(cur.blocks) ? cur.blocks : [];
    const maxChars = Math.max(1, ...blocks.map((b) => Number(b.chars || 0)));
    const selectedBlock = blocks.find((b) => b.id === this.selectedBlockId) || blocks[0] || null;
    const blockListHtml = blocks
      .map((b) => `<button type="button" class="block-row ${selectedBlock && b.id === selectedBlock.id ? 'active' : ''}" data-action="select-block" data-block-id="${escapeHtml(b.id)}">
          <span style="min-width:96px;">${escapeHtml(b.label || b.id)}</span>
          <span class="block-bar-track"><span class="block-bar-fill" style="width:${(Number(b.chars || 0) / maxChars) * 100}%"></span></span>
          <span class="mono-meta">${escapeHtml(b.chars)} 字符</span>
        </button>`)
      .join('');

    const drills = Array.isArray(cur.drill_items) ? cur.drill_items : [];
    const filteredDrills = selectedBlock
      ? drills.filter((d) =>
          d.block_key ? d.block_key === selectedBlock.key : !d.block_id || d.block_id === selectedBlock.id,
        )
      : drills;
    const drillSelectHtml = filteredDrills.length
      ? `<select data-action="select-drill-item" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:4px 8px;margin:6px 0;width:100%;">
           <option value="">整块原文 (${escapeHtml(selectedBlock?.label || '')})</option>
           ${filteredDrills.map((d, i) => `<option value="${i}" ${String(i) === String(this.selectedDrillIdx) ? 'selected' : ''}>${escapeHtml(d.label || d.name || `条目 ${i + 1}`)}</option>`).join('')}
         </select>`
      : '';
    const activeDrill = this.selectedDrillIdx !== '' ? filteredDrills[Number(this.selectedDrillIdx)] : null;
    const displayedText = activeDrill ? formatJson(activeDrill.text ?? activeDrill.value ?? activeDrill) : (selectedBlock?.text ?? formatJson(selectedBlock?.value));

    const diffs = Array.isArray(cur.diff) ? cur.diff : [];
    const activeDiff = diffs.find((d) => d.id === this.selectedDiffBlockId) || diffs[0] || null;
    const diffTableHtml = diffs.length
      ? `<div class="card">
           <div class="card-header"><span class="card-title">同阶段前序输入块级对照</span></div>
           <table class="data-table">
             <thead><tr><th>块</th><th>状态</th><th>字符变化</th></tr></thead>
             <tbody>
               ${diffs.map((d) => `<tr class="clickable" data-action="select-diff-block" data-block-id="${escapeHtml(d.id)}">
                   <td>${escapeHtml(d.label || d.id)}</td>
                   <td>${escapeHtml(DIFF_STATUS_LABELS[d.status] || d.status)}</td>
                   <td class="mono-meta">${escapeHtml(d.before?.chars ?? 0)} → ${escapeHtml(d.after?.chars ?? 0)} (${d.delta > 0 ? '+' : ''}${escapeHtml(d.delta ?? 0)})</td>
                 </tr>`).join('')}
             </tbody>
           </table>
           ${activeDiff ? `<div class="diff-pair" style="margin-top:8px;">
               <div><div class="kv-label">前次输入</div>${this._renderBoundedPre(activeDiff.before?.text ?? '未出现', `diff-before-${idx}-${activeDiff.id}`)}</div>
               <div><div class="kv-label">本次输入</div>${this._renderBoundedPre(activeDiff.after?.text ?? '已退出', `diff-after-${idx}-${activeDiff.id}`)}</div>
             </div>` : ''}
         </div>`
      : '';

    return `
      <div class="card">
        <div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px;">${turnButtons}</div>
        <div class="mono-meta" style="margin-bottom:6px;">message_chars: ${escapeHtml(cur.message_chars)} · tool_chars: ${escapeHtml(cur.tool_chars)}</div>
        ${(cur.warnings || []).map((w) => `<div class="error-banner" style="margin-bottom:6px;">${escapeHtml(w)}</div>`).join('')}
        ${blockListHtml}
        ${drillSelectHtml}
        ${this._renderBoundedPre(displayedText, `audit-block-${idx}-${selectedBlock?.id || 'none'}-${this.selectedDrillIdx}`, { style: 'margin-top:6px;' })}
      </div>
      ${diffTableHtml}
    `;
  }

  _renderRawJson(payload) {
    const audits = Array.isArray(payload.full_audit) ? payload.full_audit : null;
    if (!audits) {
      return `<div class="card">
        <div style="margin-bottom:8px;"><button type="button" class="chip-btn" data-action="load-full-audit">加载原始请求/响应 JSON (include_full=1)</button></div>
        ${this._renderBoundedPre(formatJson(payload), 'raw-payload')}
      </div>`;
    }
    const cur = audits[Math.min(this.selectedAuditTurn, audits.length - 1)];
    return `<div class="card">
      <details open><summary>raw_request (#${escapeHtml(cur.req_seq)})</summary>${this._renderBoundedPre(formatJson(cur.raw_request), `raw-req-${cur.req_seq}`)}</details>
      <details style="margin-top:8px;"><summary>raw_response</summary>${this._renderBoundedPre(formatJson(cur.raw_response), `raw-resp-${cur.req_seq}`)}</details>
    </div>`;
  }

  render() {
    if (!this.rootEl) return;
    if (this.mode === 'empty') {
      this.rootEl.innerHTML = '<div class="empty-state">点击时间轴活动、唤醒、异常钉、曲线点或事件行展开因果现场。</div>';
      return;
    }
    if (this.mode === 'loading') {
      this.rootEl.innerHTML = `<div class="empty-state">${escapeHtml(this.loadingLabel)}</div>`;
      return;
    }
    if (this.mode === 'error') {
      this.rootEl.innerHTML = `<div class="error-banner">${escapeHtml(this.errorText)}</div>`;
      return;
    }
    if (this.mode === 'event' && this.eventPayload) {
      const ev = this.eventPayload.event || this.eventPayload;
      const wid = this.eventPayload.wakeup_id || ev.wakeup_id || null;
      this.rootEl.innerHTML = `
        <div class="card">
          <div class="card-header">
            <span class="card-title">事件详情 #${escapeHtml(ev.event_seq ?? '—')} · ${escapeHtml(ev.event_type || '')}</span>
            ${wid ? `<button type="button" class="mini-btn" data-action="nav-wakeup" data-wakeup-id="${escapeHtml(wid)}">打开所属唤醒 ${escapeHtml(wid)}</button>` : ''}
          </div>
          ${this._renderBoundedPre(formatJson(ev), `event-${ev.event_seq ?? 'raw'}`)}
        </div>`;
      return;
    }

    const payload = this.wakeupPayload;
    if (!payload) return;
    const tabs = buildDrawerTabs(payload);
    const tabsHtml = `<div class="drawer-tabs">${tabs
      .map((t) => `<button type="button" class="drawer-tab-btn ${this.activeTab === t.id ? 'active' : ''}" data-action="switch-tab" data-tab="${escapeHtml(t.id)}">${escapeHtml(t.label)}${t.count ? ` (${t.count})` : ''}</button>`)
      .join('')}</div>`;

    let bodyHtml = '';
    if (this.activeTab === 'audit') bodyHtml = this._renderFullAudit(payload);
    else if (this.activeTab === 'raw') bodyHtml = this._renderRawJson(payload);
    else bodyHtml = this._renderDeltaStream(payload);

    this.rootEl.innerHTML = `
      ${this._renderWakeupHeader(payload.wakeup || {})}
      ${this._renderSituation(payload.situation, payload.compaction)}
      ${tabsHtml}
      ${bodyHtml}
    `;
  }
}
