/** @brief 多人物分轨共享时间轴渲染器、全局 Minimap 刷选带、连续使用高亮与命中检测。 */

import { computeTimeTicks, pickLodMode } from './viewport.js';

export const DEFAULT_LABEL_WIDTH = 176;
const AXIS_HEADER_HEIGHT = 30;
const GROUP_HEADER_HEIGHT = 32;
const STAY_HEIGHT = 34;
const SLOT_ROW_HEIGHT = 34;
const WAKEUP_HEIGHT = 32;
const ENERGY_SERIES_HEIGHT = 76;
const STATE_SERIES_HEIGHT = 72;
const GROUP_GAP = 10;

const KIND_COLORS = Object.freeze({
  sleep: '#5c7cfa',
  travel: '#39c5cf',
  work: '#3fb950',
  eat: '#f0883e',
  interact: '#d2a8ff',
  purchase: '#e3b341',
  search: '#58a6ff',
  assistant: '#79c0ff',
  idle: '#6e7681',
});

const KIND_STYLES = Object.freeze({
  sleep: { fill: '#2b4499', border: '#5c7cfa', text: '#f0f6fc' },
  travel: { fill: '#0e6973', border: '#39c5cf', text: '#f0f6fc' },
  work: { fill: '#1f6f3b', border: '#3fb950', text: '#f0f6fc' },
  eat: { fill: '#9a4f16', border: '#f0883e', text: '#fff8e7' },
  interact: { fill: '#5a32a3', border: '#d2a8ff', text: '#f0f6fc' },
  purchase: { fill: '#8a5d0b', border: '#e3b341', text: '#fff8e7' },
  search: { fill: '#15548a', border: '#58a6ff', text: '#f0f6fc' },
  assistant: { fill: '#125e75', border: '#79c0ff', text: '#f0f6fc' },
  idle: { fill: '#30363d', border: '#6e7681', text: '#e6edf3' },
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

export const WEATHER_ICONS = Object.freeze({
  sunny: '晴',
  cloudy: '多云',
  light_rain: '小雨',
  heavy_rain: '大雨',
  snow: '雪',
});

const UI_FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';
const MONO_FONT = 'ui-monospace, Menlo, Consolas, monospace';

const shortTimeFormatters = new Map();
const textWidthCache = new Map();
const MAX_WIDTH_CACHE = 4000;

function getShortTimeFormatter(timezone = 'UTC') {
  const tz = timezone || 'UTC';
  let fmt = shortTimeFormatters.get(tz);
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
    shortTimeFormatters.set(tz, fmt);
  }
  return fmt;
}

function formatShortTime(ts, timezone = 'UTC') {
  if (!Number.isFinite(Number(ts))) return '—';
  try {
    return getShortTimeFormatter(timezone).format(new Date(Number(ts) * 1000));
  } catch {
    return String(ts);
  }
}

/** @brief 将天气记录格式化为规范中文展示文案，条块紧凑模式省略 ×1 速度噪声。 */
export function formatWeather(weather, { compact = false } = {}) {
  if (!weather || typeof weather !== 'object') return '';
  const cond = weather.label || WEATHER_ICONS[weather.condition] || weather.condition || '';
  const hasFactor = weather.speed_factor !== undefined && weather.speed_factor !== null;
  const factorNum = hasFactor ? Number(weather.speed_factor) : null;
  const showFactor = hasFactor && (!compact || !Number.isFinite(factorNum) || factorNum !== 1);
  const factor = showFactor ? ` ×${weather.speed_factor}` : '';
  return `${cond}${factor}`.trim();
}

function colorForKind(kind) {
  return KIND_COLORS[kind] || '#79c0ff';
}

function styleForKind(kind) {
  return KIND_STYLES[kind] || { fill: '#1f4b7a', border: '#79c0ff', text: '#f0f6fc' };
}

function measureTextCached(ctx, text) {
  const key = `${ctx.font}|${text}`;
  const cached = textWidthCache.get(key);
  if (cached !== undefined) return cached;
  const width = ctx.measureText ? ctx.measureText(text).width : text.length * 10;
  if (textWidthCache.size >= MAX_WIDTH_CACHE) {
    textWidthCache.clear();
  }
  textWidthCache.set(key, width);
  return width;
}

/** @brief 按实际像素宽度裁剪标签并补全省略号，确保文本严格不越过条块边界。 */
export function fitTextToWidth(ctx, text, maxPx) {
  const raw = String(text || '');
  if (!raw || !Number.isFinite(maxPx) || maxPx < 22) return '';
  if (measureTextCached(ctx, raw) <= maxPx) return raw;
  const ellipsis = '…';
  const ellW = measureTextCached(ctx, ellipsis);
  if (ellW >= maxPx) return '';
  let lo = 1;
  let hi = raw.length - 1;
  let best = '';
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const candidate = raw.slice(0, mid) + ellipsis;
    if (measureTextCached(ctx, candidate) <= maxPx) {
      best = candidate;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return best;
}

function formatYuanShort(fen) {
  if (!Number.isFinite(Number(fen))) return '—';
  const yuan = Number(fen) / 100;
  return Math.abs(yuan) >= 1000 ? `¥${Math.round(yuan)}` : `¥${yuan.toFixed(yuan % 1 === 0 ? 0 : 1)}`;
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

function finalizeNonOverlappingBars(bars, plotRight) {
  if (!bars.length) return;
  bars.sort((a, b) => a.x - b.x || a.rawW - b.rawW);
  for (let i = 0; i < bars.length; i += 1) {
    const cur = bars[i];
    const nextX = i + 1 < bars.length ? bars[i + 1].x : plotRight;
    const avail = Math.max(0, nextX - cur.x);
    let w = cur.rawW;
    if (w < 2.2) {
      w = Math.min(2.2, avail > 0 ? Math.max(1.2, avail - 0.4) : 1.5);
    }
    if (i + 1 < bars.length && cur.x + w > nextX) {
      w = avail >= 5 ? avail - 1 : Math.max(1.2, avail - 0.3);
    } else if (i + 1 < bars.length && w >= 5 && nextX - (cur.x + w) < 1) {
      w = Math.max(4, nextX - cur.x - 1);
    }
    cur.w = Math.max(1.2, Math.min(w, Math.max(1.2, plotRight - cur.x)));
  }
}

function buildSideChainSpans(sideBars) {
  const spans = [];
  let cur = null;
  for (const bar of sideBars) {
    const gid = bar.continuousGroupId;
    const mergedLabel = bar.data?.continuous_label || null;
    if (!gid || !mergedLabel) {
      cur = null;
      continue;
    }
    if (cur && cur.groupId === gid && bar.x - (cur.x + cur.w) <= 4) {
      const right = Math.max(cur.x + cur.w, bar.x + bar.w);
      cur.w = right - cur.x;
      cur.bars.push(bar);
    } else {
      cur = {
        groupId: gid,
        label: mergedLabel,
        x: bar.x,
        y: bar.y,
        w: bar.w,
        h: bar.h,
        bars: [bar],
      };
      spans.push(cur);
    }
  }
  const activeSpans = [];
  for (const span of spans) {
    if (span.bars.length < 2 || span.w < 44) continue;
    const hasNarrowMember = span.bars.some((b) => b.w < 44);
    if (!hasNarrowMember) continue;
    for (const b of span.bars) b.coveredByChainLabel = true;
    activeSpans.push(span);
  }
  return activeSpans;
}

/** @brief 纯几何布局计算：生成多人物分轨的绘制图元与命中索引，无 DOM 依赖以供 Node 单测。 */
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
  const plotRight = labelWidth + plotWidth;
  const timezone = viewport?.timezone || options.timezone || 'UTC';
  const span = Math.max(1, viewEnd - viewStart);
  const lod = timelineData?.lod || pickLodMode(viewStart, viewEnd);
  const collapsedSet = collapsedAgents instanceof Set ? collapsedAgents : new Set(collapsedAgents || []);

  const toX = (t) => labelWidth + ((Number(t) - viewStart) / span) * plotWidth;
  const clampSpan = (t0, t1) => {
    const raw0 = toX(t0);
    const raw1 = toX(t1);
    if (raw1 < labelWidth || raw0 > plotRight) return null;
    const x0 = Math.max(labelWidth, raw0);
    const x1 = Math.min(plotRight, raw1);
    return { x: x0, rawW: Math.max(0, x1 - x0) };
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
      priority: 5,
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
      sideChainSpans: [],
      macroBars: [],
      segments: [],
      phoneEvents: [],
      wakeups: [],
      normalWakeups: [],
      anomalyWakeups: [],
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
        const bar = clampSpan(t0, t1);
        if (bar) {
          const wFull = formatWeather(stay.weather, { compact: false });
          const rect = {
            kind: 'stay',
            id: stay.session_id || `stay-${agentId}-${t0}`,
            agentId,
            x: bar.x,
            y: stayY + 4,
            w: Math.max(1.5, bar.rawW),
            rawW: bar.rawW,
            h: STAY_HEIGHT - 8,
            priority: 1,
            startTs: t0,
            endTs: t1,
            tooltip: `${stay.display_name || stay.location_id}${stay.city_id ? ` · ${stay.city_id}` : ''}\n${formatShortTime(t0, timezone)} – ${stay.left_at ? formatShortTime(t1, timezone) : '停留中'}${wFull ? `\n天气：${wFull}` : ''}`,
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
          if (px2 >= labelWidth && px1 <= plotRight && px2 - px1 >= 1) {
            groupInfo.stayConnectors.push({
              x1: Math.max(labelWidth, px1),
              x2: Math.min(plotRight, px2),
              y: stayY + STAY_HEIGHT / 2,
              crossCity: prevStay.city_id !== stay.city_id,
            });
          }
        }
        prevStay = stay;
      }
      finalizeNonOverlappingBars(groupInfo.stays, plotRight);
      y += STAY_HEIGHT;

      // 2. 主槽位与副槽位双行活动轨
      const mainY = y;
      const sideY = y + SLOT_ROW_HEIGHT;
      groupInfo.subtracks.push({ key: 'main', label: '主槽位', y: mainY, h: SLOT_ROW_HEIGHT });
      groupInfo.subtracks.push({ key: 'side', label: '副槽位', y: sideY, h: SLOT_ROW_HEIGHT });

      if (lod === 'macro' && Array.isArray(track.macro_buckets) && track.macro_buckets.length > 0) {
        for (const bucket of track.macro_buckets) {
          const bar = clampSpan(bucket.t0, bucket.t1);
          if (!bar) continue;
          const bw = Math.max(2, bar.rawW);
          const renderMacroRow = (byKind, rowY, slotLabel) => {
            const entries = Object.entries(byKind || {}).filter(([, val]) => Number(val) > 0);
            const total = entries.reduce((acc, [, val]) => acc + Number(val), 0);
            if (!total) return;
            let curY = rowY + 3;
            const availH = SLOT_ROW_HEIGHT - 6;
            for (const [kind, dur] of entries) {
              const partH = Math.max(2, (Number(dur) / total) * availH);
              groupInfo.macroBars.push({
                x: bar.x,
                y: curY,
                w: bw,
                h: Math.min(partH, rowY + SLOT_ROW_HEIGHT - 3 - curY),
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
              y: rowY + 3,
              w: bw,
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
            const bar = clampSpan(act.started_at, act.ended_at);
            if (!bar) continue;
            const hasCu = Boolean(act.continuous_group_id && act.continuous_mark && act.continuous_mark !== '—');
            const displayPhrase = hasCu && act.continuous_label ? act.continuous_label : act.label || act.kind;
            const markNote = hasCu ? `\n连续使用：${act.continuous_mark}` : '';
            const style = styleForKind(act.kind);
            const rect = {
              kind: 'activity',
              id: act.activity_id,
              agentId,
              x: bar.x,
              y: rowY + 4,
              w: Math.max(1.5, bar.rawW),
              rawW: bar.rawW,
              h: SLOT_ROW_HEIGHT - 8,
              priority: 1,
              startTs: act.started_at,
              endTs: act.ended_at,
              activityId: act.activity_id,
              wakeupId: act.wakeup_id || null,
              seq: act.accept_seq ?? null,
              continuousGroupId: act.continuous_group_id || null,
              color: style.fill,
              borderColor: style.border,
              textColor: style.text,
              coveredByChainLabel: false,
              tooltip: `[${slotName}] ${displayPhrase}\n${formatShortTime(act.started_at, timezone)} – ${formatShortTime(act.ended_at, timezone)} · ${act.status}${markNote}`,
              data: act,
            };
            targetArr.push(rect);
            items.push(rect);

            if (lod === 'micro' && Array.isArray(act.segments)) {
              for (const seg of act.segments) {
                const segBar = clampSpan(seg.start_ts, seg.end_ts);
                if (!segBar) continue;
                const segItem = {
                  kind: 'segment',
                  id: `${act.activity_id}-seg-${seg.progress_seq}`,
                  agentId,
                  x: segBar.x,
                  y: rowY + 4,
                  w: Math.max(2, segBar.rawW),
                  h: SLOT_ROW_HEIGHT - 8,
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
          finalizeNonOverlappingBars(targetArr, plotRight);
        };
        pushActivityRow(track.activities_main, mainY, groupInfo.mainBars, '主槽位');
        pushActivityRow(track.activities_side, sideY, groupInfo.sideBars, '副槽位');
        if (lod !== 'micro') {
          groupInfo.sideChainSpans = buildSideChainSpans(groupInfo.sideBars);
        }

        if (lod === 'micro') {
          for (const pe of track.phone_events || []) {
            const px = toX(pe.occurred_at);
            if (px < labelWidth || px > plotRight) continue;
            const marker = {
              kind: 'phone_event',
              id: `phone-${pe.event_seq}`,
              agentId,
              x: px - 5,
              y: sideY + 10,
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

      // 3. 唤醒与异常双层轨（异常置顶，密集常规唤醒退化为刻度细线）
      const wakeY = y;
      groupInfo.subtracks.push({ key: 'wakeups', label: '唤醒与异常', y: wakeY, h: WAKEUP_HEIGHT });
      for (const wk of track.wakeups || []) {
        const wx = toX(wk.occurred_at);
        if (wx < labelWidth || wx > plotRight) continue;
        const kind = wk.kind || 'normal';
        const isAnomaly = kind !== 'normal';
        const marker = {
          kind: 'wakeup',
          id: wk.wakeup_id || `wk-${agentId}-${wk.occurred_at}`,
          agentId,
          cx: wx,
          x: isAnomaly ? wx - 6 : wx - 4,
          y: isAnomaly ? wakeY + 2 : wakeY + 15,
          w: isAnomaly ? 12 : 8,
          h: isAnomaly ? 16 : 14,
          priority: isAnomaly ? 4 : 2,
          wakeupId: wk.wakeup_id || wk.first_anomaly_wakeup_id || null,
          color: WAKEUP_COLORS[kind] || WAKEUP_COLORS.normal,
          wakeKind: kind,
          tooltip: `唤醒 ${wk.wakeup_id || '聚合'}\n${formatShortTime(wk.occurred_at, timezone)} · 状态: ${kind}${wk.rejected_count ? ` · 拒绝 ${wk.rejected_count}` : ''}${wk.retry_count ? ` · 重试 ${wk.retry_count}` : ''}${wk.has_compaction ? ' · Compaction' : ''}`,
          data: wk,
        };
        groupInfo.wakeups.push(marker);
        if (isAnomaly) groupInfo.anomalyWakeups.push(marker);
        else groupInfo.normalWakeups.push(marker);
        items.push(marker);
      }
      y += WAKEUP_HEIGHT;

      // 4A. 能量与胃口轨 + 4B. 状态与余额轨
      const energyY = y;
      const stateY = y + ENERGY_SERIES_HEIGHT;
      const totalSeriesH = ENERGY_SERIES_HEIGHT + STATE_SERIES_HEIGHT;
      groupInfo.subtracks.push({
        key: 'energy_series',
        label: '能量与胃口',
        metrics: [
          { text: '能量 kcal', color: '#3fb950' },
          { text: '顺', color: '#3fb950' },
          { text: '腻', color: '#f85149' },
        ],
        y: energyY,
        h: ENERGY_SERIES_HEIGHT,
      });
      groupInfo.subtracks.push({
        key: 'state_series',
        label: '状态与余额',
        metrics: [
          { text: '睡眠债', color: '#d2a8ff' },
          { text: '放松', color: '#f0883e' },
          { text: '社交', color: '#39c5cf' },
          { text: '余额', color: '#58a6ff' },
        ],
        y: stateY,
        h: STATE_SERIES_HEIGHT,
      });

      const agentSeries = seriesMap.get(agentId);
      const pts = Array.isArray(agentSeries?.points) ? agentSeries.points : [];
      const balanceVals = pts.map((p) => p.balance_fen).filter((v) => Number.isFinite(v));
      const minBal = balanceVals.length ? Math.min(...balanceVals) : 0;
      const maxBal = balanceVals.length ? Math.max(...balanceVals) : 1;
      const balSpan = Math.max(100, maxBal - minBal);
      const maxKcal = Number(thresholds.maximum_energy_kcal || 2400);

      const mapEnergyY = (ratio) =>
        energyY + ENERGY_SERIES_HEIGHT - 8 - Math.min(1, Math.max(0, ratio)) * (ENERGY_SERIES_HEIGHT - 18);
      const mapStateY = (ratio) =>
        stateY + STATE_SERIES_HEIGHT - 8 - Math.min(1, Math.max(0, ratio)) * (STATE_SERIES_HEIGHT - 16);

      const energyPoly = [];
      const sleepPoly = [];
      const relaxPoly = [];
      const socialPoly = [];
      const balancePoly = [];
      let lastHitX = -Infinity;

      for (const p of pts) {
        const px = toX(p.t);
        if (px < labelWidth - 4 || px > plotRight + 4) continue;
        if (Number.isFinite(p.energy_kcal)) energyPoly.push({ x: px, y: mapEnergyY(p.energy_kcal / maxKcal) });
        if (Number.isFinite(p.sleep_deficit_hours)) {
          sleepPoly.push({ x: px, y: mapStateY(p.sleep_deficit_hours / 12) });
        }
        if (Number.isFinite(p.relaxation_need)) relaxPoly.push({ x: px, y: mapStateY(p.relaxation_need) });
        if (Number.isFinite(p.social_need)) socialPoly.push({ x: px, y: mapStateY(p.social_need) });
        if (Number.isFinite(p.balance_fen)) {
          balancePoly.push({ x: px, y: mapStateY((p.balance_fen - minBal) / balSpan) });
        }
        if (px - lastHitX >= 6 && px >= labelWidth && px <= plotRight) {
          lastHitX = px;
          items.push({
            kind: 'series_point',
            id: `sp-${agentId}-${p.t}`,
            agentId,
            x: px - 4,
            y: energyY + 2,
            w: 8,
            h: totalSeriesH - 4,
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
        if (px < labelWidth || px > plotRight) continue;
        const verdictLabel = PALATE_LABELS[pm.palate_verdict] || pm.palate_verdict || '饮食';
        const marker = {
          kind: 'palate',
          id: `palate-${pm.seq}`,
          agentId,
          x: px - 6,
          y: energyY + 3,
          w: 12,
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
        y: energyY,
        h: totalSeriesH,
        energyY,
        energyH: ENERGY_SERIES_HEIGHT,
        stateY,
        stateH: STATE_SERIES_HEIGHT,
        mode: agentSeries?.mode || 'raw',
        maxKcal,
        hungerKcal: thresholds.hunger_threshold_kcal || 800,
        emergKcal: thresholds.emergency_threshold_kcal || 400,
        hungerY: mapEnergyY((thresholds.hunger_threshold_kcal || 800) / maxKcal),
        emergY: mapEnergyY((thresholds.emergency_threshold_kcal || 400) / maxKcal),
        hasBalance: balanceVals.length > 0,
        minBalLabel: formatYuanShort(minBal),
        maxBalLabel: formatYuanShort(maxBal),
        energyPoly,
        sleepPoly,
        relaxPoly,
        socialPoly,
        balancePoly,
      };
      groupInfo.palateMarkers = palateMarkers;
      y += totalSeriesH;
    }

    groupInfo.height = y - groupStartY;
    groups.push(groupInfo);
    y += GROUP_GAP;
  }

  return {
    totalHeight: Math.max(180, y),
    labelWidth,
    plotWidth,
    lod,
    groups,
    items,
    timeTicks: computeTimeTicks(viewStart, viewEnd, timezone, plotWidth),
  };
}

function resizeCanvasIfNeeded(canvas, cssW, cssH, dpr, { syncStyleHeight = false } = {}) {
  const targetW = Math.round(cssW * dpr);
  const targetH = Math.round(cssH * dpr);
  if (syncStyleHeight && canvas.style) {
    const nextStyleH = `${cssH}px`;
    if (canvas.style.height !== nextStyleH) canvas.style.height = nextStyleH;
  }
  if (canvas.width !== targetW) canvas.width = targetW;
  if (canvas.height !== targetH) canvas.height = targetH;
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
    this.selectedActivityId = null;
    this.selectedContinuousGroupId = null;
    this.layout = null;
    this.crosshairX = null;

    this._layoutDirty = true;
    this._rafFullId = null;
    this._rafMainId = null;
    this._dragState = null;
    this._minimapDrag = null;
    this._windowListeners = [];
    this._bindEvents();
  }

  destroy() {
    const cancelRaf = globalThis.window?.cancelAnimationFrame || globalThis.cancelAnimationFrame;
    if (typeof cancelRaf === 'function') {
      if (this._rafFullId !== null) cancelRaf(this._rafFullId);
      if (this._rafMainId !== null) cancelRaf(this._rafMainId);
    }
    this._rafFullId = null;
    this._rafMainId = null;
    if (typeof globalThis.window !== 'undefined' && globalThis.window.removeEventListener) {
      for (const [type, fn] of this._windowListeners) {
        globalThis.window.removeEventListener(type, fn);
      }
    }
    this._windowListeners = [];
  }

  invalidateLayout() {
    this._layoutDirty = true;
  }

  scheduleRender() {
    const raf = globalThis.window?.requestAnimationFrame || globalThis.requestAnimationFrame;
    if (typeof raf !== 'function') {
      this.render();
      return;
    }
    if (this._rafFullId !== null) return;
    this._rafFullId = raf(() => {
      this._rafFullId = null;
      this.render();
    });
  }

  _scheduleOverlayPaint() {
    const raf = globalThis.window?.requestAnimationFrame || globalThis.requestAnimationFrame;
    if (typeof raf !== 'function') {
      this.renderMain();
      return;
    }
    if (this._rafMainId !== null || this._rafFullId !== null) return;
    this._rafMainId = raf(() => {
      this._rafMainId = null;
      this.renderMain();
    });
  }

  setData({ timelineData, seriesData, minimapData } = {}) {
    if (timelineData !== undefined) {
      this.timelineData = timelineData;
      if (timelineData?.minimap) this.minimapData = timelineData.minimap;
    }
    if (seriesData !== undefined) this.seriesData = seriesData;
    if (minimapData !== undefined) this.minimapData = minimapData;
    this._layoutDirty = true;
    this.render();
  }

  setCollapsedAgents(setOrArray) {
    this.collapsedAgents = setOrArray instanceof Set ? setOrArray : new Set(setOrArray || []);
    this._layoutDirty = true;
    this.render();
  }

  setSelectedActivity(activityId, continuousGroupId = null) {
    const nextAid = activityId || null;
    const nextGid = continuousGroupId || null;
    if (this.selectedActivityId === nextAid && this.selectedContinuousGroupId === nextGid) return;
    this.selectedActivityId = nextAid;
    this.selectedContinuousGroupId = nextGid;
    this._scheduleOverlayPaint();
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
        const nextCrosshair = x >= DEFAULT_LABEL_WIDTH ? Math.round(x) : null;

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
        const hoverChanged = hit?.id !== this.hoveredItem?.id;
        const crosshairChanged = nextCrosshair !== this.crosshairX;
        this.crosshairX = nextCrosshair;
        this.hoveredItem = hit;
        this.onHover(hit, ev.clientX, ev.clientY);
        if (hoverChanged || crosshairChanged) {
          this._scheduleOverlayPaint();
        }
      });

      this.timelineCanvas.addEventListener('mouseleave', () => {
        if (this.crosshairX === null && this.hoveredItem === null) return;
        this.crosshairX = null;
        this.hoveredItem = null;
        this.onHover(null, 0, 0);
        this._scheduleOverlayPaint();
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
        this.selectedActivityId = hit.activityId || null;
        this.selectedContinuousGroupId = hit.continuousGroupId || null;
        this._scheduleOverlayPaint();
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
          this._scheduleOverlayPaint();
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
    resizeCanvasIfNeeded(canvas, cssW, cssH, dpr);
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

  _ensureLayout() {
    if (!this._layoutDirty && this.layout) return this.layout;
    this.layout = summarizeTrackLayout(
      this.timelineData,
      this.seriesData,
      this.viewport,
      this.collapsedAgents,
      { labelWidth: DEFAULT_LABEL_WIDTH },
    );
    this._layoutDirty = false;
    return this.layout;
  }

  _drawDayBandsAndTicks(ctx, layout, cssW, cssH) {
    const labelW = layout.labelWidth;
    const majorXs = [];
    for (const tick of layout.timeTicks) {
      if (tick.isMajor && tick.kind === 'day') {
        const tx = labelW + this.viewport.timeToX(tick.t);
        if (tx >= labelW && tx <= cssW) majorXs.push(tx);
      }
    }
    if (majorXs.length > 0) {
      const bounds = [labelW, ...majorXs, cssW];
      ctx.fillStyle = 'rgba(255, 255, 255, 0.018)';
      for (let i = 0; i < bounds.length - 1; i += 2) {
        const w = bounds[i + 1] - bounds[i];
        if (w > 1) ctx.fillRect(bounds[i], AXIS_HEADER_HEIGHT, w, cssH - AXIS_HEADER_HEIGHT);
      }
    }

    ctx.fillStyle = '#161b22';
    ctx.fillRect(0, 0, cssW, AXIS_HEADER_HEIGHT);
    ctx.strokeStyle = '#30363d';
    ctx.beginPath();
    ctx.moveTo(0, AXIS_HEADER_HEIGHT);
    ctx.lineTo(cssW, AXIS_HEADER_HEIGHT);
    ctx.stroke();

    for (const tick of layout.timeTicks) {
      const tx = labelW + this.viewport.timeToX(tick.t);
      if (tx < labelW || tx > cssW) continue;
      ctx.strokeStyle = tick.isMajor ? 'rgba(139, 148, 158, 0.34)' : 'rgba(48, 54, 61, 0.45)';
      ctx.beginPath();
      ctx.moveTo(tx, AXIS_HEADER_HEIGHT);
      ctx.lineTo(tx, cssH);
      ctx.stroke();
      ctx.font = tick.isMajor ? `600 12px ${MONO_FONT}` : `11px ${MONO_FONT}`;
      ctx.fillStyle = tick.isMajor ? '#f0f6fc' : '#8b949e';
      ctx.fillText(tick.label, tx + 4, 19);
    }
  }

  _drawSubtrackLabels(ctx, layout, grp, cssW) {
    const labelW = layout.labelWidth;
    for (const sub of grp.subtracks) {
      ctx.fillStyle = '#161b22';
      ctx.fillRect(0, sub.y, labelW, sub.h);
      ctx.fillStyle = '#c9d1d9';
      ctx.font = `500 12px ${UI_FONT}`;
      if (Array.isArray(sub.metrics) && sub.metrics.length > 0) {
        ctx.fillText(sub.label, 12, sub.y + 22);
        ctx.font = `600 11px ${UI_FONT}`;
        let mx = 12;
        let my = sub.y + 40;
        for (const m of sub.metrics) {
          const itemW = measureTextCached(ctx, m.text) + 12;
          if (mx + itemW > labelW - 6 && mx > 12) {
            mx = 12;
            my += 16;
          }
          ctx.fillStyle = m.color;
          ctx.fillRect(mx, my - 7, 6, 6);
          ctx.fillText(m.text, mx + 9, my);
          mx += itemW + 4;
        }
      } else {
        ctx.fillText(sub.label, 12, sub.y + sub.h / 2 + 4);
      }
      ctx.strokeStyle = '#21262d';
      ctx.beginPath();
      ctx.moveTo(0, sub.y + sub.h);
      ctx.lineTo(cssW, sub.y + sub.h);
      ctx.stroke();
    }
  }

  _drawBarLabel(ctx, x, y, w, h, text, color, font) {
    const avail = w - 10;
    if (avail < 22 || !text) return;
    ctx.font = font;
    const fitted = fitTextToWidth(ctx, text, avail);
    if (!fitted) return;
    ctx.save();
    ctx.beginPath();
    ctx.rect(x + 2, y, Math.max(0, w - 4), h);
    ctx.clip();
    ctx.fillStyle = color;
    ctx.fillText(fitted, x + 5, y + h / 2 + 4);
    ctx.restore();
  }

  _drawWakeups(ctx, grp) {
    const normals = grp.normalWakeups || [];
    for (let i = 0; i < normals.length; i += 1) {
      const wk = normals[i];
      const prevGap = i > 0 ? wk.cx - normals[i - 1].cx : Infinity;
      const nextGap = i + 1 < normals.length ? normals[i + 1].cx - wk.cx : Infinity;
      const dense = Math.min(prevGap, nextGap) < 9;
      const isHovered = this.hoveredItem?.id === wk.id;
      const cy = wk.y + wk.h / 2;
      if (dense && !isHovered) {
        ctx.fillStyle = 'rgba(88, 166, 255, 0.58)';
        ctx.fillRect(wk.cx - 0.75, wk.y + 2, 1.5, 9);
      } else {
        ctx.fillStyle = isHovered ? '#ffffff' : wk.color;
        ctx.beginPath();
        ctx.arc(wk.cx, cy, isHovered ? 4.5 : 3.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    for (const wk of grp.anomalyWakeups || []) {
      const isHovered = this.hoveredItem?.id === wk.id;
      const cx = wk.cx;
      const cy = wk.y + wk.h / 2;
      ctx.fillStyle = wk.color;
      ctx.beginPath();
      ctx.moveTo(cx, cy - 6);
      ctx.lineTo(cx + 6, cy + 5);
      ctx.lineTo(cx - 6, cy + 5);
      ctx.closePath();
      ctx.fill();
      if (isHovered) {
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.lineWidth = 1;
      }
    }
  }

  _drawSeriesBands(ctx, layout, grp) {
    const s = grp.series;
    if (!s) return;
    const labelW = layout.labelWidth;
    const plotW = layout.plotWidth;
    const plotRight = labelW + plotW;

    // 4A. 能量与胃口带
    ctx.fillStyle = 'rgba(210, 153, 34, 0.10)';
    ctx.fillRect(labelW, s.hungerY, plotW, Math.max(0, s.emergY - s.hungerY));
    ctx.fillStyle = 'rgba(248, 81, 73, 0.14)';
    ctx.fillRect(labelW, s.emergY, plotW, Math.max(0, s.energyY + s.energyH - s.emergY));

    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = 'rgba(210, 153, 34, 0.45)';
    ctx.beginPath();
    ctx.moveTo(labelW, s.hungerY);
    ctx.lineTo(plotRight, s.hungerY);
    ctx.stroke();
    ctx.strokeStyle = 'rgba(248, 81, 73, 0.50)';
    ctx.beginPath();
    ctx.moveTo(labelW, s.emergY);
    ctx.lineTo(plotRight, s.emergY);
    ctx.stroke();
    ctx.setLineDash([]);

    const drawPoly = (poly, stroke, width = 1.5) => {
      if (poly.length < 2) return;
      ctx.strokeStyle = stroke;
      ctx.lineWidth = width;
      ctx.beginPath();
      ctx.moveTo(poly[0].x, poly[0].y);
      for (let i = 1; i < poly.length; i += 1) ctx.lineTo(poly[i].x, poly[i].y);
      ctx.stroke();
      ctx.lineWidth = 1;
    };

    if (s.energyPoly.length >= 2) {
      ctx.fillStyle = 'rgba(63, 185, 80, 0.12)';
      ctx.beginPath();
      ctx.moveTo(s.energyPoly[0].x, s.energyY + s.energyH - 1);
      for (const pt of s.energyPoly) ctx.lineTo(pt.x, pt.y);
      ctx.lineTo(s.energyPoly[s.energyPoly.length - 1].x, s.energyY + s.energyH - 1);
      ctx.closePath();
      ctx.fill();
    }
    drawPoly(s.energyPoly, '#3fb950', 2.0);

    for (const pm of grp.palateMarkers) {
      ctx.fillStyle = pm.verdict === 'familiar' ? '#3fb950' : '#f85149';
      const cx = pm.x + pm.w / 2;
      const cy = pm.y + pm.h / 2;
      ctx.beginPath();
      ctx.moveTo(cx, cy - 4.5);
      ctx.lineTo(cx + 4.5, cy);
      ctx.lineTo(cx, cy + 4.5);
      ctx.lineTo(cx - 4.5, cy);
      ctx.closePath();
      ctx.fill();
    }

    // 能量右侧参考刻度标签
    ctx.font = `10px ${MONO_FONT}`;
    ctx.fillStyle = '#8b949e';
    ctx.fillText(`${Math.round(s.maxKcal)}`, plotRight - 34, s.energyY + 12);
    ctx.fillStyle = '#d29922';
    ctx.fillText(`${Math.round(s.hungerKcal)}`, plotRight - 28, Math.max(s.energyY + 22, s.hungerY - 2));
    ctx.fillStyle = '#f85149';
    ctx.fillText(`${Math.round(s.emergKcal)}`, plotRight - 28, Math.min(s.energyY + s.energyH - 4, s.emergY - 2));

    // 4B. 状态与余额带
    drawPoly(s.sleepPoly, '#d2a8ff', 1.5);
    drawPoly(s.relaxPoly, '#f0883e', 1.4);
    drawPoly(s.socialPoly, '#39c5cf', 1.4);
    drawPoly(s.balancePoly, '#58a6ff', 1.8);

    if (s.hasBalance) {
      ctx.font = `10px ${MONO_FONT}`;
      ctx.fillStyle = '#79c0ff';
      ctx.fillText(s.maxBalLabel, plotRight - Math.max(38, measureTextCached(ctx, s.maxBalLabel) + 6), s.stateY + 12);
      ctx.fillText(
        s.minBalLabel,
        plotRight - Math.max(38, measureTextCached(ctx, s.minBalLabel) + 6),
        s.stateY + s.stateH - 5,
      );
    }

    ctx.strokeStyle = '#30363d';
    ctx.beginPath();
    ctx.moveTo(labelW, s.y + s.h);
    ctx.lineTo(plotRight, s.y + s.h);
    ctx.stroke();
  }

  renderMain() {
    const canvas = this.timelineCanvas;
    if (!canvas || !canvas.getContext) return;
    const layout = this._ensureLayout();
    const dpr = globalThis.devicePixelRatio || 1;
    const cssW = layout.labelWidth + layout.plotWidth;
    const cssH = layout.totalHeight;
    resizeCanvasIfNeeded(canvas, cssW, cssH, dpr, { syncStyleHeight: true });

    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#0d1117';
    ctx.fillRect(0, 0, cssW, cssH);

    this._drawDayBandsAndTicks(ctx, layout, cssW, cssH);

    const activeContinuousId =
      this.hoveredItem?.continuousGroupId || this.selectedContinuousGroupId || null;

    for (const grp of layout.groups) {
      // 人物标题栏
      ctx.fillStyle = '#1f2630';
      ctx.fillRect(0, grp.y, cssW, GROUP_HEADER_HEIGHT);
      ctx.fillStyle = grp.color;
      ctx.fillRect(0, grp.y, 5, GROUP_HEADER_HEIGHT);
      ctx.fillStyle = '#f0f6fc';
      ctx.font = `600 13px ${UI_FONT}`;
      ctx.fillText(`${grp.collapsed ? '▶' : '▼'} ${grp.name} (#${grp.agentId})`, 12, grp.y + 21);

      if (grp.collapsed) continue;

      this._drawSubtrackLabels(ctx, layout, grp, cssW);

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
        const isHovered = this.hoveredItem?.id === stay.id;
        if (stay.w < 4) {
          ctx.fillStyle = 'rgba(57, 197, 207, 0.45)';
          ctx.fillRect(stay.x, stay.y + 2, Math.max(1.5, stay.w), stay.h - 4);
          continue;
        }
        ctx.fillStyle = isHovered ? 'rgba(57, 197, 207, 0.34)' : 'rgba(57, 197, 207, 0.18)';
        ctx.strokeStyle = isHovered ? '#79e4ec' : 'rgba(57, 197, 207, 0.55)';
        ctx.fillRect(stay.x, stay.y, stay.w, stay.h);
        ctx.strokeRect(stay.x + 0.5, stay.y + 0.5, Math.max(1, stay.w - 1), Math.max(1, stay.h - 1));
        const wCompact = formatWeather(stay.data.weather, { compact: true });
        const text = `${stay.data.display_name || ''}${wCompact ? ` · ${wCompact}` : ''}`;
        this._drawBarLabel(ctx, stay.x, stay.y, stay.w, stay.h, text, '#e6edf3', `12px ${UI_FONT}`);
      }

      // 2. 宏观看板与中微观活动条
      for (const mb of grp.macroBars) {
        ctx.fillStyle = mb.color;
        ctx.fillRect(mb.x, mb.y, mb.w, mb.h);
      }

      const drawActivityBars = (bars) => {
        for (const bar of bars) {
          const isChainHighlighted = activeContinuousId && bar.continuousGroupId === activeContinuousId;
          const isSelected = this.selectedActivityId && bar.activityId === this.selectedActivityId;
          const isHovered = this.hoveredItem?.id === bar.id;
          ctx.fillStyle = bar.color;
          ctx.globalAlpha = bar.data.status === 'cancelled' ? 0.62 : 0.94;
          ctx.fillRect(bar.x, bar.y, bar.w, bar.h);
          ctx.globalAlpha = 1.0;
          if (bar.w >= 4 && !isChainHighlighted && !isSelected && !isHovered) {
            ctx.strokeStyle = bar.borderColor;
            ctx.strokeRect(bar.x + 0.5, bar.y + 0.5, Math.max(1, bar.w - 1), Math.max(1, bar.h - 1));
          }
          if (isChainHighlighted || isSelected || isHovered) {
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 2;
            ctx.strokeRect(bar.x, bar.y, bar.w, bar.h);
            ctx.lineWidth = 1;
          }
          if (!bar.coveredByChainLabel) {
            this._drawBarLabel(
              ctx,
              bar.x,
              bar.y,
              bar.w,
              bar.h,
              bar.data.label || bar.data.kind || '',
              bar.textColor,
              `600 12px ${UI_FONT}`,
            );
          }
        }
      };
      drawActivityBars(grp.mainBars);
      drawActivityBars(grp.sideBars);

      for (const chain of grp.sideChainSpans) {
        this._drawBarLabel(ctx, chain.x, chain.y, chain.w, chain.h, chain.label, '#f0f6fc', `600 12px ${UI_FONT}`);
      }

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

      // 3. 唤醒与异常双层轨
      this._drawWakeups(ctx, grp);

      // 4. 能量与胃口 + 状态与余额双带曲线
      this._drawSeriesBands(ctx, layout, grp);
    }

    // 左侧标签列边界线
    ctx.strokeStyle = '#30363d';
    ctx.beginPath();
    ctx.moveTo(layout.labelWidth, 0);
    ctx.lineTo(layout.labelWidth, cssH);
    ctx.stroke();

    // 鼠标十字准线
    if (this.crosshairX !== null && this.crosshairX >= layout.labelWidth) {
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
