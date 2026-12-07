/** @brief 多人物四子轨共享时间轴渲染器、全局 Minimap 刷选带、连续使用高亮与命中检测。 */

import { computeTimeTicks, pickLodMode } from './viewport.js';

export const DEFAULT_LABEL_WIDTH = 164;
const AXIS_HEADER_HEIGHT = 26;
const GROUP_HEADER_HEIGHT = 28;
const STAY_HEIGHT = 28;
const SLOT_ROW_HEIGHT = 24;
const WAKEUP_HEIGHT = 24;
const SERIES_HEIGHT = 76;
const GROUP_GAP = 8;

const KIND_COLORS = Object.freeze({
  sleep: '#4c6ef5',
  travel: '#39c5cf',
  work: '#3fb950',
  eat: '#f0883e',
  interact: '#d2a8ff',
  purchase: '#e3b341',
  search: '#58a6ff',
  assistant: '#a5d6ff',
  idle: '#6e7681',
});

const WAKEUP_COLORS = Object.freeze({
  normal: '#58a6ff',
  rejected: '#f85149',
  retry: '#d29922',
  compacted: '#d2a8ff',
  sub_session: '#39c5cf',
});

const PALATE_LABELS = Object.freeze({
  fatigued: '吃腻',
  store_fatigued: '店腻',
  familiar: '吃顺口',
});

const WEATHER_ICONS = Object.freeze({
  sunny: '晴',
  cloudy: '阴',
  rainy: '雨',
  heavy_rain: '暴雨',
  snowy: '雪',
  windy: '风',
});

function formatShortTime(ts, timezone = 'UTC') {
  if (!Number.isFinite(Number(ts))) return '—';
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: timezone || 'UTC',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    }).format(new Date(Number(ts) * 1000));
  } catch {
    return String(ts);
  }
}

function formatWeather(weather) {
  if (!weather || typeof weather !== 'object') return '';
  const cond = WEATHER_ICONS[weather.condition] || weather.condition || '';
  const factor = weather.speed_factor !== undefined && weather.speed_factor !== null ? ` ×${weather.speed_factor}` : '';
  return `${cond}${factor}`.trim();
}

function colorForKind(kind) {
  return KIND_COLORS[kind] || '#79c0ff';
}

/** @brief 命中测试：按优先级与覆盖面积返回坐标 (x, y) 下最顶层的可交互图元。 */
export function hitTestTrack(layoutItems, x, y) {
  if (!Array.isArray(layoutItems)) return null;
  let best = null;
  let bestScore = -Infinity;
  for (let i = 0; i < layoutItems.length; i += 1) {
    const item = layoutItems[i];
    if (x < item.x || x > item.x + item.w || y < item.y || y > item.y + item.h) continue;
    const priority = item.priority ?? 1;
    const area = Math.max(1, item.w * item.h);
    const score = priority * 1e9 - area + i * 1e-3;
    if (score > bestScore) {
      bestScore = score;
      best = item;
    }
  }
  return best;
}

/** @brief 纯几何布局计算：生成多人物四子轨的绘制图元与命中索引，无 DOM 依赖以供 Node 单测。 */
export function summarizeTrackLayout(
  timelineData,
  seriesData,
  viewport,
  collapsedAgents = new Set(),
  options = {},
) {
  const labelWidth = options.labelWidth ?? DEFAULT_LABEL_WIDTH;
  const viewStart = Number(viewport?.viewStart ?? timelineData?.start ?? 0);
  const viewEnd = Number(viewport?.viewEnd ?? timelineData?.end ?? viewStart + 86400);
  const plotWidth = Math.max(200, Number(viewport?.widthPx ?? 1200));
  const timezone = viewport?.timezone || options.timezone || 'UTC';
  const span = Math.max(1, viewEnd - viewStart);
  const lod = timelineData?.lod || pickLodMode(viewStart, viewEnd);
  const collapsedSet = collapsedAgents instanceof Set ? collapsedAgents : new Set(collapsedAgents || []);

  const toX = (t) => labelWidth + ((Number(t) - viewStart) / span) * plotWidth;
  const clampBar = (t0, t1) => {
    const x0 = Math.max(labelWidth, toX(t0));
    const x1 = Math.min(labelWidth + plotWidth, toX(t1));
    if (x1 < labelWidth || x0 > labelWidth + plotWidth) return null;
    return { x: x0, w: Math.max(3, x1 - x0) };
  };

  const tracks = Array.isArray(timelineData?.tracks) ? timelineData.tracks : [];
  const seriesMap = new Map();
  for (const agentSeries of seriesData?.agents || []) {
    seriesMap.set(agentSeries.agent_id, agentSeries);
  }
  const thresholds = seriesData?.thresholds || {
    maximum_energy_kcal: 2400,
    hunger_threshold_kcal: 800,
    emergency_threshold_kcal: 400,
  };

  const items = [];
  const groups = [];
  let y = AXIS_HEADER_HEIGHT;

  for (const track of tracks) {
    const agentId = track.agent_id;
    const collapsed = collapsedSet.has(agentId);
    const groupStartY = y;
    const groupHeader = {
      kind: 'agent_toggle',
      id: `agent-toggle-${agentId}`,
      agentId,
      x: 0,
      y,
      w: labelWidth,
      h: GROUP_HEADER_HEIGHT,
      priority: 4,
      tooltip: `${track.name} (#${agentId}) · 点击${collapsed ? '展开' : '折叠'}分轨`,
      data: { agentId, name: track.name, collapsed },
    };
    items.push(groupHeader);
    y += GROUP_HEADER_HEIGHT;

    const groupInfo = {
      agentId,
      name: track.name,
      color: track.color || '#58a6ff',
      collapsed,
      y: groupStartY,
      subtracks: [],
      stays: [],
      stayConnectors: [],
      mainBars: [],
      sideBars: [],
      macroBars: [],
      segments: [],
      phoneEvents: [],
      wakeups: [],
      series: null,
      palateMarkers: [],
    };

    if (!collapsed) {
      // 1. 地点停留与跨城连线轨
      const stayY = y;
      groupInfo.subtracks.push({ key: 'stays', label: '地点停留', y: stayY, h: STAY_HEIGHT });
      const stays = Array.isArray(track.stays) ? track.stays : [];
      let prevStay = null;
      for (const stay of stays) {
        const t0 = stay.entered_at;
        const t1 = stay.left_at ?? viewEnd;
        const bar = clampBar(t0, t1);
        if (bar) {
          const wText = formatWeather(stay.weather);
          const rect = {
            kind: 'stay',
            id: stay.session_id || `stay-${agentId}-${t0}`,
            agentId,
            x: bar.x,
            y: stayY + 3,
            w: bar.w,
            h: STAY_HEIGHT - 6,
            priority: 1,
            startTs: t0,
            endTs: t1,
            tooltip: `${stay.display_name || stay.location_id}${stay.city_id ? ` · ${stay.city_id}` : ''}\n${formatShortTime(t0, timezone)} – ${stay.left_at ? formatShortTime(t1, timezone) : '停留中'}${wText ? `\n天气：${wText}` : ''}`,
            data: stay,
          };
          groupInfo.stays.push(rect);
          items.push(rect);
        }
        if (
          prevStay &&
          (prevStay.city_id !== stay.city_id || prevStay.location_id !== stay.location_id)
        ) {
          const px1 = toX(prevStay.left_at ?? t0);
          const px2 = toX(t0);
          if (px2 >= labelWidth && px1 <= labelWidth + plotWidth) {
            groupInfo.stayConnectors.push({
              x1: Math.max(labelWidth, px1),
              x2: Math.min(labelWidth + plotWidth, px2),
              y: stayY + STAY_HEIGHT / 2,
              crossCity: prevStay.city_id !== stay.city_id,
            });
          }
        }
        prevStay = stay;
      }
      y += STAY_HEIGHT;

      // 2. 主槽位与副槽位双行活动轨
      const mainY = y;
      const sideY = y + SLOT_ROW_HEIGHT;
      groupInfo.subtracks.push({ key: 'main', label: '主槽位', y: mainY, h: SLOT_ROW_HEIGHT });
      groupInfo.subtracks.push({ key: 'side', label: '副槽位', y: sideY, h: SLOT_ROW_HEIGHT });

      if (lod === 'macro' && Array.isArray(track.macro_buckets) && track.macro_buckets.length > 0) {
        for (const bucket of track.macro_buckets) {
          const bar = clampBar(bucket.t0, bucket.t1);
          if (!bar) continue;
          const renderMacroRow = (byKind, rowY, slotLabel) => {
            const entries = Object.entries(byKind || {}).filter(([, val]) => Number(val) > 0);
            const total = entries.reduce((acc, [, val]) => acc + Number(val), 0);
            if (!total) return;
            let curY = rowY + 2;
            const availH = SLOT_ROW_HEIGHT - 4;
            for (const [kind, dur] of entries) {
              const partH = Math.max(2, (Number(dur) / total) * availH);
              groupInfo.macroBars.push({
                x: bar.x,
                y: curY,
                w: bar.w,
                h: Math.min(partH, rowY + SLOT_ROW_HEIGHT - 2 - curY),
                color: colorForKind(kind),
                kind,
              });
              curY += partH;
            }
            const summary = entries.map(([k, v]) => `${k}: ${Math.round(Number(v) / 60)}m`).join(' · ');
            items.push({
              kind: 'macro_bucket',
              id: `macro-${slotLabel}-${agentId}-${bucket.t0}`,
              agentId,
              x: bar.x,
              y: rowY + 2,
              w: bar.w,
              h: availH,
              priority: 1,
              startTs: bucket.t0,
              endTs: bucket.t1,
              tooltip: `${slotLabel}（${formatShortTime(bucket.t0, timezone)} – ${formatShortTime(bucket.t1, timezone)}）\n${summary}\n双击聚焦放大`,
              data: bucket,
            });
          };
          renderMacroRow(bucket.main_by_kind, mainY, '主槽位');
          renderMacroRow(bucket.side_by_kind, sideY, '副槽位');
        }
      } else {
        const pushActivityRow = (list, rowY, targetArr, slotName) => {
          for (const act of list || []) {
            const bar = clampBar(act.started_at, act.ended_at);
            if (!bar) continue;
            const markNote = act.continuous_mark && act.continuous_mark !== '—' ? `\n连续使用：${act.continuous_mark}` : '';
            const rect = {
              kind: 'activity',
              id: act.activity_id,
              agentId,
              x: bar.x,
              y: rowY + 3,
              w: bar.w,
              h: SLOT_ROW_HEIGHT - 6,
              priority: 1,
              startTs: act.started_at,
              endTs: act.ended_at,
              activityId: act.activity_id,
              continuousGroupId: act.continuous_group_id || null,
              color: colorForKind(act.kind),
              tooltip: `[${slotName}] ${act.label || act.kind}\n${formatShortTime(act.started_at, timezone)} – ${formatShortTime(act.ended_at, timezone)} · ${act.status}${markNote}`,
              data: act,
            };
            targetArr.push(rect);
            items.push(rect);

            if (lod === 'micro' && Array.isArray(act.segments)) {
              for (const seg of act.segments) {
                const segBar = clampBar(seg.start_ts, seg.end_ts);
                if (!segBar) continue;
                const segItem = {
                  kind: 'segment',
                  id: `${act.activity_id}-seg-${seg.progress_seq}`,
                  agentId,
                  x: segBar.x,
                  y: rowY + 3,
                  w: segBar.w,
                  h: SLOT_ROW_HEIGHT - 6,
                  priority: 2,
                  startTs: seg.start_ts,
                  endTs: seg.end_ts,
                  activityId: act.activity_id,
                  continuousGroupId: act.continuous_group_id || null,
                  seq: seg.progress_seq,
                  tooltip: `执行段 #${seg.progress_seq}${seg.content_title ? ` · 《${seg.content_title}》` : ''}\n${formatShortTime(seg.start_ts, timezone)} – ${formatShortTime(seg.end_ts, timezone)}`,
                  data: seg,
                };
                groupInfo.segments.push(segItem);
                items.push(segItem);
              }
            }
          }
        };
        pushActivityRow(track.activities_main, mainY, groupInfo.mainBars, '主槽位');
        pushActivityRow(track.activities_side, sideY, groupInfo.sideBars, '副槽位');

        if (lod === 'micro') {
          for (const pe of track.phone_events || []) {
            const px = toX(pe.occurred_at);
            if (px < labelWidth || px > labelWidth + plotWidth) continue;
            const marker = {
              kind: 'phone_event',
              id: `phone-${pe.event_seq}`,
              agentId,
              x: px - 5,
              y: sideY + 6,
              w: 10,
              h: 12,
              priority: 3,
              seq: pe.event_seq,
              tooltip: `${pe.label || pe.kind}\n${formatShortTime(pe.occurred_at, timezone)} · #${pe.event_seq}`,
              data: pe,
            };
            groupInfo.phoneEvents.push(marker);
            items.push(marker);
          }
        }
      }
      y += SLOT_ROW_HEIGHT * 2;

      // 3. 唤醒与异常事件轨
      const wakeY = y;
      groupInfo.subtracks.push({ key: 'wakeups', label: '唤醒与异常', y: wakeY, h: WAKEUP_HEIGHT });
      for (const wk of track.wakeups || []) {
        const wx = toX(wk.occurred_at);
        if (wx < labelWidth || wx > labelWidth + plotWidth) continue;
        const kind = wk.kind || 'normal';
        const marker = {
          kind: 'wakeup',
          id: wk.wakeup_id || `wk-${agentId}-${wk.occurred_at}`,
          agentId,
          x: wx - 5,
          y: wakeY + 4,
          w: 10,
          h: WAKEUP_HEIGHT - 8,
          priority: kind === 'normal' ? 2 : 3,
          wakeupId: wk.wakeup_id || wk.first_anomaly_wakeup_id || null,
          color: WAKEUP_COLORS[kind] || WAKEUP_COLORS.normal,
          wakeKind: kind,
          tooltip: `唤醒 ${wk.wakeup_id || '聚合'}\n${formatShortTime(wk.occurred_at, timezone)} · 状态: ${kind}${wk.rejected_count ? ` · 拒绝 ${wk.rejected_count}` : ''}${wk.retry_count ? ` · 重试 ${wk.retry_count}` : ''}${wk.has_compaction ? ' · Compaction' : ''}`,
          data: wk,
        };
        groupInfo.wakeups.push(marker);
        items.push(marker);
      }
      y += WAKEUP_HEIGHT;

      // 4. 身体四维、饥饿警戒底色、余额曲线与胃口结论标记
      const seriesY = y;
      groupInfo.subtracks.push({ key: 'series', label: '身体与余额', y: seriesY, h: SERIES_HEIGHT });
      const agentSeries = seriesMap.get(agentId);
      const pts = Array.isArray(agentSeries?.points) ? agentSeries.points : [];
      const balanceVals = pts.map((p) => p.balance_fen).filter((v) => Number.isFinite(v));
      const minBal = balanceVals.length ? Math.min(...balanceVals) : 0;
      const maxBal = balanceVals.length ? Math.max(...balanceVals) : 1;
      const balSpan = Math.max(100, maxBal - minBal);
      const maxKcal = Number(thresholds.maximum_energy_kcal || 2400);

      const mapValY = (ratio) => seriesY + SERIES_HEIGHT - 6 - Math.min(1, Math.max(0, ratio)) * (SERIES_HEIGHT - 12);

      const energyPoly = [];
      const sleepPoly = [];
      const relaxPoly = [];
      const socialPoly = [];
      const balancePoly = [];
      let lastHitX = -Infinity;

      for (const p of pts) {
        const px = toX(p.t);
        if (px < labelWidth - 4 || px > labelWidth + plotWidth + 4) continue;
        if (Number.isFinite(p.energy_kcal)) energyPoly.push({ x: px, y: mapValY(p.energy_kcal / maxKcal) });
        if (Number.isFinite(p.sleep_deficit_hours)) sleepPoly.push({ x: px, y: mapValY(p.sleep_deficit_hours / 24) });
        if (Number.isFinite(p.relaxation_need)) relaxPoly.push({ x: px, y: mapValY(p.relaxation_need) });
        if (Number.isFinite(p.social_need)) socialPoly.push({ x: px, y: mapValY(p.social_need) });
        if (Number.isFinite(p.balance_fen)) {
          balancePoly.push({ x: px, y: mapValY((p.balance_fen - minBal) / balSpan) });
        }
        if (px - lastHitX >= 6 && px >= labelWidth && px <= labelWidth + plotWidth) {
          lastHitX = px;
          items.push({
            kind: 'series_point',
            id: `sp-${agentId}-${p.t}`,
            agentId,
            x: px - 4,
            y: seriesY + 2,
            w: 8,
            h: SERIES_HEIGHT - 4,
            priority: 0,
            t: p.t,
            tooltip: `${track.name} @ ${formatShortTime(p.t, timezone)}\n能量: ${p.energy_kcal ?? '—'} kcal · 睡眠债: ${p.sleep_deficit_hours ?? '—'}h\n放松需: ${p.relaxation_need ?? '—'} · 社交需: ${p.social_need ?? '—'}\n余额: ${Number.isFinite(p.balance_fen) ? (p.balance_fen / 100).toFixed(2) + ' 元' : '—'}`,
            data: p,
          });
        }
      }

      const palateMarkers = [];
      for (const pm of agentSeries?.palate_markers || []) {
        const px = toX(pm.t);
        if (px < labelWidth || px > labelWidth + plotWidth) continue;
        const verdictLabel = PALATE_LABELS[pm.palate_verdict] || pm.palate_verdict || '饮食';
        const marker = {
          kind: 'palate',
          id: `palate-${pm.seq}`,
          agentId,
          x: px - 5,
          y: seriesY + 4,
          w: 10,
          h: 12,
          priority: 3,
          seq: pm.seq,
          verdict: pm.palate_verdict,
          tooltip: `胃口结论：${verdictLabel} (${pm.name || pm.display_name || '—'})\n${pm.store_name ? `门店：${pm.store_name} · ` : ''}品质：${pm.quality ?? '—'} · Δ放松 ${pm.applied_delta ?? 0}\n${formatShortTime(pm.t, timezone)} · #${pm.seq}`,
          data: pm,
        };
        palateMarkers.push(marker);
        items.push(marker);
      }

      groupInfo.series = {
        y: seriesY,
        h: SERIES_HEIGHT,
        mode: agentSeries?.mode || 'raw',
        hungerY: mapValY((thresholds.hunger_threshold_kcal || 800) / maxKcal),
        emergY: mapValY((thresholds.emergency_threshold_kcal || 400) / maxKcal),
        energyPoly,
        sleepPoly,
        relaxPoly,
        socialPoly,
        balancePoly,
      };
      groupInfo.palateMarkers = palateMarkers;
      y += SERIES_HEIGHT;
    }

    groupInfo.height = y - groupStartY;
    groups.push(groupInfo);
    y += GROUP_GAP;
  }

  return {
    totalHeight: Math.max(160, y),
    labelWidth,
    plotWidth,
    lod,
    groups,
    items,
    timeTicks: computeTimeTicks(viewStart, viewEnd, timezone),
  };
}

/** @brief Canvas 2D 多人物分轨与 Minimap 刷选交互控制器。 */
export class TimelineCanvasRenderer {
  constructor({
    minimapCanvas,
    timelineCanvas,
    viewport,
    onSelect = () => {},
    onHover = () => {},
    onToggleAgent = () => {},
  }) {
    this.minimapCanvas = minimapCanvas;
    this.timelineCanvas = timelineCanvas;
    this.viewport = viewport;
    this.onSelect = onSelect;
    this.onHover = onHover;
    this.onToggleAgent = onToggleAgent;

    this.timelineData = null;
    this.seriesData = null;
    this.minimapData = null;
    this.collapsedAgents = new Set();
    this.hoveredItem = null;
    this.selectedContinuousGroupId = null;
    this.layout = null;
    this.crosshairX = null;

    this._dragState = null;
    this._minimapDrag = null;
    this._windowListeners = [];
    this._bindEvents();
  }

  destroy() {
    if (typeof globalThis.window !== 'undefined' && globalThis.window.removeEventListener) {
      for (const [type, fn] of this._windowListeners) {
        globalThis.window.removeEventListener(type, fn);
      }
    }
    this._windowListeners = [];
  }

  setData({ timelineData, seriesData, minimapData } = {}) {
    if (timelineData !== undefined) {
      this.timelineData = timelineData;
      if (timelineData?.minimap) this.minimapData = timelineData.minimap;
    }
    if (seriesData !== undefined) this.seriesData = seriesData;
    if (minimapData !== undefined) this.minimapData = minimapData;
    this.render();
  }

  setCollapsedAgents(setOrArray) {
    this.collapsedAgents = setOrArray instanceof Set ? setOrArray : new Set(setOrArray || []);
    this.render();
  }

  _bindEvents() {
    if (this.timelineCanvas?.addEventListener) {
      this.timelineCanvas.addEventListener('wheel', (ev) => {
        ev.preventDefault();
        const rect = this.timelineCanvas.getBoundingClientRect();
        const x = ev.clientX - rect.left;
        const anchorPx = Math.max(0, Math.min(this.viewport.widthPx, x - DEFAULT_LABEL_WIDTH));
        const factor = ev.deltaY < 0 ? 0.78 : 1.28;
        this.viewport.zoomAt(anchorPx, factor);
      }, { passive: false });

      this.timelineCanvas.addEventListener('mousedown', (ev) => {
        if (ev.button !== 0) return;
        const rect = this.timelineCanvas.getBoundingClientRect();
        this._dragState = {
          startX: ev.clientX - rect.left,
          lastX: ev.clientX - rect.left,
          startY: ev.clientY - rect.top,
          moved: false,
        };
      });

      this.timelineCanvas.addEventListener('mousemove', (ev) => {
        if (this._dragState && typeof globalThis.window !== 'undefined') return;
        const rect = this.timelineCanvas.getBoundingClientRect();
        const x = ev.clientX - rect.left;
        const y = ev.clientY - rect.top;
        this.crosshairX = x >= DEFAULT_LABEL_WIDTH ? x : null;

        if (this._dragState) {
          const dx = x - this._dragState.lastX;
          if (Math.abs(x - this._dragState.startX) > 4) this._dragState.moved = true;
          this._dragState.lastX = x;
          if (this._dragState.moved) {
            this.viewport.panByPx(dx);
            return;
          }
        }

        const hit = this.layout ? hitTestTrack(this.layout.items, x, y) : null;
        this.hoveredItem = hit;
        this.renderMain();
        this.onHover(hit, ev.clientX, ev.clientY);
      });

      this.timelineCanvas.addEventListener('mouseleave', () => {
        this.crosshairX = null;
        this.hoveredItem = null;
        this.renderMain();
        this.onHover(null, 0, 0);
      });

      this.timelineCanvas.addEventListener('mouseup', (ev) => {
        if (!this._dragState) return;
        const wasMoved = this._dragState.moved;
        this._dragState = null;
        if (wasMoved) return;
        const rect = this.timelineCanvas.getBoundingClientRect();
        const x = ev.clientX - rect.left;
        const y = ev.clientY - rect.top;
        const hit = this.layout ? hitTestTrack(this.layout.items, x, y) : null;
        if (!hit) return;
        if (hit.kind === 'agent_toggle') {
          this.onToggleAgent(hit.agentId);
          return;
        }
        this.selectedContinuousGroupId = hit.continuousGroupId || null;
        this.renderMain();
        this.onSelect(hit);
      });

      this.timelineCanvas.addEventListener('dblclick', (ev) => {
        const rect = this.timelineCanvas.getBoundingClientRect();
        const x = ev.clientX - rect.left;
        const y = ev.clientY - rect.top;
        const hit = this.layout ? hitTestTrack(this.layout.items, x, y) : null;
        if (hit && Number.isFinite(hit.startTs) && Number.isFinite(hit.endTs)) {
          this.viewport.focusRange(hit.startTs, hit.endTs);
          return;
        }
        if (x >= DEFAULT_LABEL_WIDTH) {
          const t = this.viewport.xToTime(x - DEFAULT_LABEL_WIDTH);
          this.viewport.focusRange(t - 1800, t + 1800);
        }
      });
    }

    const xToMinimapTime = (clientX) => {
      const rect = this.minimapCanvas.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
      return this.viewport.minTime + ratio * (this.viewport.maxTime - this.viewport.minTime);
    };

    const commitMinimapDrag = (drag) => {
      if (drag.moved) {
        const s = Math.min(drag.t0, drag.t1);
        const e = Math.max(drag.t0, drag.t1);
        this.viewport.setRange(s, Math.max(s + this.viewport.minSpan, e), 'brush');
      } else {
        const half = this.viewport.span / 2;
        this.viewport.setRange(drag.t0 - half, drag.t0 + half, 'brush');
      }
    };

    if (typeof globalThis.window !== 'undefined' && globalThis.window.addEventListener) {
      const onWinMove = (ev) => {
        if (this._dragState && this.timelineCanvas) {
          const rect = this.timelineCanvas.getBoundingClientRect();
          const x = ev.clientX - rect.left;
          const dx = x - this._dragState.lastX;
          if (Math.abs(x - this._dragState.startX) > 4) this._dragState.moved = true;
          this._dragState.lastX = x;
          if (this._dragState.moved) this.viewport.panByPx(dx);
        }
        if (this._minimapDrag && this.minimapCanvas) {
          const t1 = xToMinimapTime(ev.clientX);
          if (Math.abs(t1 - this._minimapDrag.t0) > (this.viewport.maxTime - this.viewport.minTime) * 0.005) {
            this._minimapDrag.moved = true;
          }
          this._minimapDrag.t1 = t1;
          this.renderMinimap();
        }
      };
      const onWinUp = () => {
        if (this._dragState) {
          this._dragState = null;
          this.renderMain();
        }
        if (this._minimapDrag) {
          const drag = this._minimapDrag;
          this._minimapDrag = null;
          commitMinimapDrag(drag);
          this.renderMinimap();
        }
      };
      globalThis.window.addEventListener('mousemove', onWinMove);
      globalThis.window.addEventListener('mouseup', onWinUp);
      this._windowListeners.push(['mousemove', onWinMove], ['mouseup', onWinUp]);
    }

    if (this.minimapCanvas?.addEventListener) {
      this.minimapCanvas.addEventListener('mousedown', (ev) => {
        if (ev.button !== 0) return;
        const t0 = xToMinimapTime(ev.clientX);
        this._minimapDrag = { t0, t1: t0, moved: false };
      });

      this.minimapCanvas.addEventListener('mousemove', (ev) => {
        if (!this._minimapDrag || typeof globalThis.window !== 'undefined') return;
        const t1 = xToMinimapTime(ev.clientX);
        if (Math.abs(t1 - this._minimapDrag.t0) > (this.viewport.maxTime - this.viewport.minTime) * 0.005) {
          this._minimapDrag.moved = true;
        }
        this._minimapDrag.t1 = t1;
        this.renderMinimap();
      });

      this.minimapCanvas.addEventListener('mouseup', () => {
        if (!this._minimapDrag) return;
        const drag = this._minimapDrag;
        this._minimapDrag = null;
        commitMinimapDrag(drag);
        this.renderMinimap();
      });
    }
  }

  render() {
    this.renderMinimap();
    this.renderMain();
  }

  renderMinimap() {
    const canvas = this.minimapCanvas;
    if (!canvas || !canvas.getContext) return;
    const dpr = globalThis.devicePixelRatio || 1;
    const cssW = Math.max(200, canvas.clientWidth || DEFAULT_LABEL_WIDTH + this.viewport.widthPx);
    const cssH = Math.max(40, canvas.clientHeight || 54);
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    ctx.fillStyle = '#161b22';
    ctx.fillRect(0, 0, cssW, cssH);

    const buckets = this.minimapData?.buckets || [];
    const maxTok = Math.max(1, ...buckets.map((b) => Number(b.tokens || 0)));
    const totalSpan = Math.max(1, this.viewport.maxTime - this.viewport.minTime);
    const toMX = (t) => ((t - this.viewport.minTime) / totalSpan) * cssW;

    for (const b of buckets) {
      const bx0 = toMX(b.t0);
      const bx1 = Math.max(bx0 + 1.5, toMX(b.t1));
      const h = (Number(b.tokens || 0) / maxTok) * (cssH - 12);
      ctx.fillStyle = 'rgba(88, 166, 255, 0.35)';
      ctx.fillRect(bx0, cssH - h - 2, bx1 - bx0, h);
      if (b.anomalies > 0 || b.failed > 0) {
        ctx.fillStyle = b.failed > 0 ? '#f85149' : '#d29922';
        ctx.fillRect(bx0, 2, Math.max(2, bx1 - bx0), 4);
      }
    }

    const vs = toMX(this.viewport.viewStart);
    const ve = Math.max(vs + 4, toMX(this.viewport.viewEnd));
    ctx.fillStyle = 'rgba(0, 0, 0, 0.45)';
    ctx.fillRect(0, 0, vs, cssH);
    ctx.fillRect(ve, 0, Math.max(0, cssW - ve), cssH);
    ctx.strokeStyle = '#58a6ff';
    ctx.lineWidth = 1.5;
    ctx.strokeRect(vs, 1, ve - vs, cssH - 2);

    if (this._minimapDrag?.moved) {
      const ds = toMX(Math.min(this._minimapDrag.t0, this._minimapDrag.t1));
      const de = toMX(Math.max(this._minimapDrag.t0, this._minimapDrag.t1));
      ctx.fillStyle = 'rgba(57, 197, 207, 0.25)';
      ctx.fillRect(ds, 0, de - ds, cssH);
    }
  }

  renderMain() {
    const canvas = this.timelineCanvas;
    if (!canvas || !canvas.getContext) return;
    this.layout = summarizeTrackLayout(
      this.timelineData,
      this.seriesData,
      this.viewport,
      this.collapsedAgents,
      { labelWidth: DEFAULT_LABEL_WIDTH },
    );

    const dpr = globalThis.devicePixelRatio || 1;
    const cssW = this.layout.labelWidth + this.layout.plotWidth;
    const cssH = this.layout.totalHeight;
    canvas.style.height = `${cssH}px`;
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);

    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#0d1117';
    ctx.fillRect(0, 0, cssW, cssH);

    // 顶部时间刻度轴与网格线
    ctx.fillStyle = '#161b22';
    ctx.fillRect(0, 0, cssW, AXIS_HEADER_HEIGHT);
    ctx.strokeStyle = '#30363d';
    ctx.beginPath();
    ctx.moveTo(0, AXIS_HEADER_HEIGHT);
    ctx.lineTo(cssW, AXIS_HEADER_HEIGHT);
    ctx.stroke();

    ctx.font = '11px ui-monospace, Menlo, Consolas, monospace';
    for (const tick of this.layout.timeTicks) {
      const tx = this.layout.labelWidth + this.viewport.timeToX(tick.t);
      if (tx < this.layout.labelWidth || tx > cssW) continue;
      ctx.strokeStyle = tick.isMajor ? '#30363d' : '#1b2129';
      ctx.beginPath();
      ctx.moveTo(tx, AXIS_HEADER_HEIGHT);
      ctx.lineTo(tx, cssH);
      ctx.stroke();
      ctx.fillStyle = tick.isMajor ? '#e6edf3' : '#8b949e';
      ctx.fillText(tick.label, tx + 3, 17);
    }

    const activeContinuousId =
      this.hoveredItem?.continuousGroupId || this.selectedContinuousGroupId || null;

    for (const grp of this.layout.groups) {
      // 人物标题栏
      ctx.fillStyle = '#1f2630';
      ctx.fillRect(0, grp.y, cssW, GROUP_HEADER_HEIGHT);
      ctx.fillStyle = grp.color;
      ctx.fillRect(0, grp.y, 5, GROUP_HEADER_HEIGHT);
      ctx.fillStyle = '#e6edf3';
      ctx.font = '600 12px -apple-system, BlinkMacSystemFont, sans-serif';
      ctx.fillText(`${grp.collapsed ? '▶' : '▼'} ${grp.name} (#${grp.agentId})`, 12, grp.y + 18);

      if (grp.collapsed) continue;

      // 子轨左侧标签与水平分隔线
      for (const sub of grp.subtracks) {
        ctx.fillStyle = '#161b22';
        ctx.fillRect(0, sub.y, this.layout.labelWidth, sub.h);
        ctx.fillStyle = '#8b949e';
        ctx.font = '11px -apple-system, BlinkMacSystemFont, sans-serif';
        ctx.fillText(sub.label, 12, sub.y + sub.h / 2 + 4);
        ctx.strokeStyle = '#21262d';
        ctx.beginPath();
        ctx.moveTo(0, sub.y + sub.h);
        ctx.lineTo(cssW, sub.y + sub.h);
        ctx.stroke();
      }

      // 1. 跨城连线与地点停留
      for (const conn of grp.stayConnectors) {
        ctx.strokeStyle = conn.crossCity ? '#d2a8ff' : '#39c5cf';
        ctx.setLineDash(conn.crossCity ? [4, 3] : []);
        ctx.beginPath();
        ctx.moveTo(conn.x1, conn.y);
        ctx.lineTo(conn.x2, conn.y);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      for (const stay of grp.stays) {
        ctx.fillStyle = 'rgba(57, 197, 207, 0.22)';
        ctx.strokeStyle = 'rgba(57, 197, 207, 0.65)';
        ctx.fillRect(stay.x, stay.y, stay.w, stay.h);
        ctx.strokeRect(stay.x, stay.y, stay.w, stay.h);
        if (stay.w > 48) {
          const wIcon = formatWeather(stay.data.weather);
          const text = `${stay.data.display_name || ''}${wIcon ? ` ${wIcon}` : ''}`;
          ctx.fillStyle = '#e6edf3';
          ctx.font = '11px sans-serif';
          ctx.fillText(text.slice(0, Math.floor(stay.w / 9)), stay.x + 5, stay.y + 15);
        }
      }

      // 2. 宏观看板与中微观活动条
      for (const mb of grp.macroBars) {
        ctx.fillStyle = mb.color;
        ctx.fillRect(mb.x, mb.y, mb.w, mb.h);
      }

      const drawActivityBars = (bars) => {
        for (const bar of bars) {
          const isChainHighlighted = activeContinuousId && bar.continuousGroupId === activeContinuousId;
          const isHovered = this.hoveredItem?.id === bar.id;
          ctx.fillStyle = bar.color;
          ctx.globalAlpha = bar.data.status === 'cancelled' ? 0.5 : 0.85;
          ctx.fillRect(bar.x, bar.y, bar.w, bar.h);
          ctx.globalAlpha = 1.0;
          if (isChainHighlighted || isHovered) {
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 2;
            ctx.strokeRect(bar.x, bar.y, bar.w, bar.h);
            ctx.lineWidth = 1;
          }
          if (bar.w > 34) {
            ctx.fillStyle = '#0d1117';
            ctx.font = '600 11px sans-serif';
            ctx.fillText((bar.data.label || bar.data.kind || '').slice(0, Math.floor(bar.w / 8)), bar.x + 4, bar.y + 13);
          }
        }
      };
      drawActivityBars(grp.mainBars);
      drawActivityBars(grp.sideBars);

      for (const seg of grp.segments) {
        ctx.strokeStyle = 'rgba(13, 17, 23, 0.75)';
        ctx.beginPath();
        ctx.moveTo(seg.x, seg.y);
        ctx.lineTo(seg.x, seg.y + seg.h);
        ctx.stroke();
      }
      for (const pe of grp.phoneEvents) {
        ctx.fillStyle = '#f2cc60';
        ctx.beginPath();
        ctx.moveTo(pe.x + 5, pe.y);
        ctx.lineTo(pe.x + 10, pe.y + 6);
        ctx.lineTo(pe.x + 5, pe.y + 12);
        ctx.lineTo(pe.x, pe.y + 6);
        ctx.closePath();
        ctx.fill();
      }

      // 3. 唤醒标记
      for (const wk of grp.wakeups) {
        ctx.fillStyle = wk.color;
        const cx = wk.x + wk.w / 2;
        const cy = wk.y + wk.h / 2;
        if (wk.wakeKind === 'normal') {
          ctx.beginPath();
          ctx.arc(cx, cy, 4, 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.beginPath();
          ctx.moveTo(cx, cy - 6);
          ctx.lineTo(cx + 5, cy + 5);
          ctx.lineTo(cx - 5, cy + 5);
          ctx.closePath();
          ctx.fill();
        }
      }

      // 4. 身体饥饿警戒底色 + 曲线 + 胃口结论标记
      if (grp.series) {
        const s = grp.series;
        const plotRight = this.layout.labelWidth + this.layout.plotWidth;
        ctx.fillStyle = 'rgba(210, 153, 34, 0.10)';
        ctx.fillRect(this.layout.labelWidth, s.hungerY, this.layout.plotWidth, Math.max(0, s.emergY - s.hungerY));
        ctx.fillStyle = 'rgba(248, 81, 73, 0.14)';
        ctx.fillRect(this.layout.labelWidth, s.emergY, this.layout.plotWidth, Math.max(0, s.y + s.h - s.emergY));

        const drawPoly = (poly, stroke, width = 1.4) => {
          if (poly.length < 2) return;
          ctx.strokeStyle = stroke;
          ctx.lineWidth = width;
          ctx.beginPath();
          ctx.moveTo(poly[0].x, poly[0].y);
          for (let i = 1; i < poly.length; i += 1) ctx.lineTo(poly[i].x, poly[i].y);
          ctx.stroke();
          ctx.lineWidth = 1;
        };
        drawPoly(s.energyPoly, '#3fb950', 1.8);
        drawPoly(s.sleepPoly, '#d2a8ff', 1.2);
        drawPoly(s.relaxPoly, '#d29922', 1.2);
        drawPoly(s.socialPoly, '#39c5cf', 1.1);
        drawPoly(s.balancePoly, '#58a6ff', 1.5);

        for (const pm of grp.palateMarkers) {
          ctx.fillStyle = pm.verdict === 'familiar' ? '#3fb950' : '#f85149';
          ctx.fillRect(pm.x + 2, pm.y + 2, 6, 6);
        }
        ctx.strokeStyle = '#30363d';
        ctx.beginPath();
        ctx.moveTo(this.layout.labelWidth, s.y + s.h);
        ctx.lineTo(plotRight, s.y + s.h);
        ctx.stroke();
      }
    }

    // 左侧标签列边界线
    ctx.strokeStyle = '#30363d';
    ctx.beginPath();
    ctx.moveTo(this.layout.labelWidth, 0);
    ctx.lineTo(this.layout.labelWidth, cssH);
    ctx.stroke();

    // 鼠标十字准线
    if (this.crosshairX !== null && this.crosshairX >= this.layout.labelWidth) {
      ctx.strokeStyle = 'rgba(230, 237, 243, 0.35)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(this.crosshairX, AXIS_HEADER_HEIGHT);
      ctx.lineTo(this.crosshairX, cssH);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }
}
