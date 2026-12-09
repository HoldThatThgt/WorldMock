/** @brief 零 DOM 依赖的共享像素时间视口（TimeViewport）、LOD 判定与跨夏令时时间刻度计算。 */

export const PRESET_SPANS = Object.freeze({
  all: null,
  month: 30 * 86400,
  week: 7 * 86400,
  day: 86400,
  '6h': 6 * 3600,
  '1h': 3600,
  全程: null,
  月: 30 * 86400,
  周: 7 * 86400,
  日: 86400,
  '6小时': 6 * 3600,
  '1小时': 3600,
});

const formatterCache = new Map();

function getFormatter(timezone) {
  const tz = timezone || 'UTC';
  let fmt = formatterCache.get(tz);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    });
    formatterCache.set(tz, fmt);
  }
  return fmt;
}

function getZonedParts(epochSec, timezone) {
  const parts = getFormatter(timezone).formatToParts(new Date(epochSec * 1000));
  const out = {};
  for (const part of parts) {
    if (part.type !== 'literal') out[part.type] = Number(part.value);
  }
  return {
    year: out.year,
    month: out.month,
    day: out.day,
    hour: out.hour === 24 ? 0 : out.hour,
    minute: out.minute,
    second: out.second,
  };
}

function zonedWallToEpoch(year, month, day, hour, minute, second, timezone, anchorEpoch = null) {
  const wallUtc = Date.UTC(year, month - 1, day, hour, minute, second) / 1000;
  let guess = wallUtc;
  if (anchorEpoch !== null) {
    const p = getZonedParts(anchorEpoch, timezone);
    const anchorWallUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
    guess = wallUtc - (anchorWallUtc - anchorEpoch);
  }
  for (let i = 0; i < 3; i += 1) {
    const p = getZonedParts(guess, timezone);
    const actualWallUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
    const diff = wallUtc - actualWallUtc;
    if (diff === 0) break;
    guess += diff;
  }
  return Math.round(guess);
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function formatLocalDate(parts) {
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`;
}

/** @brief 根据视口跨度判定细节层次：<=6小时为 micro，<=7天为 meso，>7天为 macro。 */
export function pickLodMode(viewStart, viewEnd) {
  const spanDays = (Number(viewEnd) - Number(viewStart)) / 86400.0;
  if (spanDays <= 0.25) return 'micro';
  if (spanDays <= 7.0) return 'meso';
  return 'macro';
}

const TICK_STEPS = Object.freeze([
  60,
  300,
  900,
  1800,
  3600,
  2 * 3600,
  3 * 3600,
  4 * 3600,
  6 * 3600,
  12 * 3600,
  86400,
  2 * 86400,
  7 * 86400,
  14 * 86400,
]);

function pickTickStep(span, widthPx) {
  const safeWidth = Math.max(240, Number(widthPx) || 1200);
  const approxStep = (span * 95) / safeWidth;
  for (const step of TICK_STEPS) {
    if (step >= approxStep) return step;
  }
  return 14 * 86400;
}

/** @brief 生成按目标时区与视口像素密度自适应对齐（跨夏令时严格对齐本地零点/整点）的刻度数组。 */
export function computeTimeTicks(viewStart, viewEnd, timezone = 'UTC', widthPx = 1200) {
  const start = Math.floor(Number(viewStart));
  const end = Math.ceil(Number(viewEnd));
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return [];

  const span = end - start;
  const tz = timezone || 'UTC';
  const ticks = [];
  const stepSec = pickTickStep(span, widthPx);

  if (stepSec >= 86400) {
    const dayStep = Math.max(1, Math.round(stepSec / 86400));
    const startParts = getZonedParts(start, tz);
    let dayIndex = 0;
    let cursorParts = { year: startParts.year, month: startParts.month, day: startParts.day };
    while (true) {
      const midnight = zonedWallToEpoch(
        cursorParts.year,
        cursorParts.month,
        cursorParts.day,
        0,
        0,
        0,
        tz,
        start,
      );
      if (midnight > end) break;
      if (midnight >= start && dayIndex % dayStep === 0) {
        const p = getZonedParts(midnight, tz);
        ticks.push({
          t: midnight,
          label: `${pad2(p.month)}-${pad2(p.day)}`,
          isMajor: true,
          localDate: formatLocalDate(p),
          kind: 'day',
        });
      }
      const nextUtc = new Date(Date.UTC(cursorParts.year, cursorParts.month - 1, cursorParts.day + 1));
      cursorParts = {
        year: nextUtc.getUTCFullYear(),
        month: nextUtc.getUTCMonth() + 1,
        day: nextUtc.getUTCDate(),
      };
      dayIndex += 1;
    }
    return ticks;
  }

  if (stepSec >= 3600) {
    const hourStep = Math.max(1, Math.round(stepSec / 3600));
    const showZeroTime = span <= 1.5 * 86400;
    const minMidnightGap = stepSec * 0.55;
    const p0 = getZonedParts(start, tz);
    let cursor = zonedWallToEpoch(p0.year, p0.month, p0.day, p0.hour, 0, 0, tz, start);
    const rawTicks = [];
    const midnights = [];
    while (cursor <= end) {
      if (cursor >= start) {
        const p = getZonedParts(cursor, tz);
        const isMidnight = p.hour === 0;
        if (isMidnight || p.hour % hourStep === 0) {
          if (isMidnight) midnights.push(cursor);
          rawTicks.push({
            t: cursor,
            label: isMidnight
              ? showZeroTime
                ? `${pad2(p.month)}-${pad2(p.day)} 00:00`
                : `${pad2(p.month)}-${pad2(p.day)}`
              : `${pad2(p.hour)}:00`,
            isMajor: isMidnight,
            localDate: formatLocalDate(p),
            kind: isMidnight ? 'day' : 'hour',
          });
        }
      }
      const pCur = getZonedParts(cursor + 3600, tz);
      const nextHour = zonedWallToEpoch(pCur.year, pCur.month, pCur.day, pCur.hour, 0, 0, tz, cursor + 3600);
      cursor = nextHour > cursor ? nextHour : cursor + 3600;
    }
    for (const tick of rawTicks) {
      if (!tick.isMajor && midnights.some((mt) => Math.abs(tick.t - mt) < minMidnightGap)) {
        continue;
      }
      ticks.push(tick);
    }
    return ticks;
  }

  const first = Math.ceil(start / stepSec) * stepSec;
  for (let t = first; t <= end; t += stepSec) {
    const p = getZonedParts(t, tz);
    const isMajor = p.minute === 0;
    ticks.push({
      t,
      label: isMajor && p.hour === 0 ? `${pad2(p.month)}-${pad2(p.day)} 00:00` : `${pad2(p.hour)}:${pad2(p.minute)}`,
      isMajor,
      localDate: formatLocalDate(p),
      kind: isMajor ? 'hour' : 'minute',
    });
  }
  return ticks;
}

/** @brief 共享像素时间视口模型，维护全局边界、双向投影、缩放平移与订阅通知。 */
export class TimeViewport {
  constructor({
    minTime = 0,
    maxTime = 86400,
    viewStart = null,
    viewEnd = null,
    widthPx = 1200,
    minSpan = 60,
    timezone = 'UTC',
  } = {}) {
    this.minTime = Number(minTime);
    this.maxTime = Math.max(this.minTime + 1, Number(maxTime));
    this.widthPx = Math.max(200, Number(widthPx) || 1200);
    this.minSpan = Math.max(1, Number(minSpan) || 60);
    this.timezone = timezone || 'UTC';
    this.listeners = new Set();

    const initStart = viewStart !== null && viewStart !== undefined ? Number(viewStart) : this.minTime;
    const initEnd = viewEnd !== null && viewEnd !== undefined ? Number(viewEnd) : this.maxTime;
    const clamped = this._clampWindow(initStart, initEnd);
    this.viewStart = clamped.start;
    this.viewEnd = clamped.end;
  }

  get span() {
    return this.viewEnd - this.viewStart;
  }

  get lod() {
    return pickLodMode(this.viewStart, this.viewEnd);
  }

  _clampWindow(rawStart, rawEnd) {
    const total = Math.max(1, this.maxTime - this.minTime);
    const effMinSpan = Math.min(this.minSpan, total);
    let span = Math.max(effMinSpan, Number(rawEnd) - Number(rawStart));
    if (span >= total) {
      return { start: this.minTime, end: this.maxTime };
    }
    let start = Number(rawStart);
    if (!Number.isFinite(start)) start = this.minTime;
    if (start < this.minTime) start = this.minTime;
    if (start + span > this.maxTime) start = this.maxTime - span;
    return { start: Math.round(start), end: Math.round(start + span) };
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  _notify(reason = 'update') {
    for (const fn of this.listeners) {
      fn(this, reason);
    }
  }

  setWidth(widthPx) {
    const next = Math.max(200, Math.round(Number(widthPx) || 1200));
    if (next !== this.widthPx) {
      this.widthPx = next;
      this._notify('resize');
    }
  }

  setTimezone(timezone) {
    if (timezone && timezone !== this.timezone) {
      this.timezone = timezone;
      this._notify('timezone');
    }
  }

  setBounds(minTime, maxTime, { extendRight = false } = {}) {
    const prevSpan = this.span;
    const wasAtRight = this.isAtRightEdge();
    const wasFull = this.viewStart <= this.minTime && this.viewEnd >= this.maxTime;
    this.minTime = Number(minTime);
    this.maxTime = Math.max(this.minTime + 1, Number(maxTime));

    let nextStart = this.viewStart;
    let nextEnd = this.viewEnd;
    if (extendRight && wasFull) {
      nextStart = this.minTime;
      nextEnd = this.maxTime;
    } else if (extendRight && wasAtRight) {
      nextEnd = this.maxTime;
      nextStart = Math.max(this.minTime, nextEnd - prevSpan);
    }
    const clamped = this._clampWindow(nextStart, nextEnd);
    this.viewStart = clamped.start;
    this.viewEnd = clamped.end;
    this._notify('bounds');
  }

  setRange(start, end, reason = 'range') {
    const clamped = this._clampWindow(start, end);
    if (clamped.start === this.viewStart && clamped.end === this.viewEnd) return false;
    this.viewStart = clamped.start;
    this.viewEnd = clamped.end;
    this._notify(reason);
    return true;
  }

  timeToX(t) {
    const span = this.viewEnd - this.viewStart;
    if (span <= 0) return 0;
    return ((Number(t) - this.viewStart) / span) * this.widthPx;
  }

  xToTime(x) {
    const span = this.viewEnd - this.viewStart;
    return this.viewStart + (Number(x) / this.widthPx) * span;
  }

  zoomAt(anchorPx, factor) {
    const total = this.maxTime - this.minTime;
    const effMinSpan = Math.min(this.minSpan, total);
    const ratio = Math.min(1, Math.max(0, Number(anchorPx) / this.widthPx));
    const anchorTime = this.xToTime(ratio * this.widthPx);
    const targetSpan = Math.min(total, Math.max(effMinSpan, this.span * Number(factor)));
    const rawStart = anchorTime - ratio * targetSpan;
    return this.setRange(rawStart, rawStart + targetSpan, 'zoom');
  }

  panByPx(deltaPx) {
    const deltaTime = -(Number(deltaPx) / this.widthPx) * this.span;
    return this.setRange(this.viewStart + deltaTime, this.viewEnd + deltaTime, 'pan');
  }

  panByFraction(fraction) {
    const deltaTime = Number(fraction) * this.span;
    return this.setRange(this.viewStart + deltaTime, this.viewEnd + deltaTime, 'pan');
  }

  applyPreset(presetKey, anchorTime = null) {
    const span = PRESET_SPANS[presetKey];
    if (span === undefined) return false;
    if (span === null) {
      return this.setRange(this.minTime, this.maxTime, 'preset');
    }
    const center = anchorTime !== null ? Number(anchorTime) : (this.viewStart + this.viewEnd) / 2;
    return this.setRange(center - span / 2, center + span / 2, 'preset');
  }

  /** @brief 双击时间段或活动条聚焦放大至微观尺度（<=6 小时）。 */
  focusRange(startTs, endTs, { padFraction = 0.2, maxMicroSpan = 21600 } = {}) {
    const s = Number(startTs);
    const e = Math.max(s + 1, Number(endTs));
    const mid = (s + e) / 2;
    const rawSpan = Math.max(this.minSpan, (e - s) * (1 + padFraction * 2));
    const targetSpan = Math.min(maxMicroSpan, Math.max(this.minSpan, rawSpan));
    return this.setRange(mid - targetSpan / 2, mid + targetSpan / 2, 'focus');
  }

  handleKey(key, { shiftKey = false } = {}) {
    const step = shiftKey ? 0.5 : 0.25;
    switch (key) {
      case 'ArrowLeft':
      case 'a':
      case 'A':
        return this.panByFraction(-step);
      case 'ArrowRight':
      case 'd':
      case 'D':
        return this.panByFraction(step);
      case '+':
      case '=':
      case 'w':
      case 'W':
        return this.zoomAt(this.widthPx / 2, 0.6);
      case '-':
      case '_':
      case 's':
      case 'S':
        return this.zoomAt(this.widthPx / 2, 1.5);
      case '0':
      case 'Home':
        return this.applyPreset('all');
      default:
        return false;
    }
  }

  isAtRightEdge(toleranceSec = 60) {
    return this.viewEnd >= this.maxTime - toleranceSec;
  }
}
