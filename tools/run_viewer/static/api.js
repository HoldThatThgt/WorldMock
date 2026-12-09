/** @brief 本地只读 HTTP 接口客户端，内置 AbortController 请求取消去抖与统一英文错误解析。 */

const pendingChannels = new Map();

/** @brief 统一接口异常类，保留 HTTP 状态码与后端错误码。 */
export class ApiError extends Error {
  constructor(message, { status = 0, code = 'NETWORK_ERROR', payload = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

/** @brief 取消指定通道上尚未完成的在途请求。 */
export function abortChannel(channel) {
  const entry = pendingChannels.get(channel);
  if (!entry) return;
  if (entry.timerId !== null) clearTimeout(entry.timerId);
  if (entry.controller) entry.controller.abort();
  pendingChannels.delete(channel);
}

/** @brief 取消全部在途请求。 */
export function clearPendingRequests() {
  for (const channel of Array.from(pendingChannels.keys())) {
    abortChannel(channel);
  }
}

/** @brief 构造去除空值参数后的查询串。 */
function buildQueryString(params = {}) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : '';
}

/** @brief 从响应中解析统一英文错误信息。 */
async function parseErrorResponse(response) {
  let payload = null;
  let text = '';
  try {
    text = await response.text();
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = null;
  }
  const message =
    (payload && typeof payload.error === 'string' && payload.error.trim()) ||
    (text && text.trim()) ||
    `HTTP ${response.status} ${response.statusText || 'Request failed'}`.trim();
  const code = (payload && typeof payload.code === 'string' && payload.code) || `HTTP_${response.status}`;
  return new ApiError(message, { status: response.status, code, payload });
}

/** @brief 执行单次可取消请求（同通道新请求自动取消前序在途请求）。 */
async function requestJson(url, { method = 'GET', body = null, channel = null, signal = null, debounceMs = 0 } = {}) {
  if (channel) abortChannel(channel);

  const fetchImpl = globalThis.fetch;
  if (typeof fetchImpl !== 'function') {
    throw new ApiError('Fetch API is unavailable in current runtime', { code: 'FETCH_UNAVAILABLE' });
  }

  const Controller = globalThis.AbortController;
  const controller = typeof Controller === 'function' ? new Controller() : null;
  const entry = { controller, timerId: null };

  if (signal && controller) {
    if (signal.aborted) {
      controller.abort(signal.reason);
    } else {
      signal.addEventListener('abort', () => controller.abort(signal.reason), { once: true });
    }
  }

  if (channel) pendingChannels.set(channel, entry);

  if (debounceMs > 0) {
    await new Promise((resolve, reject) => {
      const onAbort = () => {
        if (entry.timerId !== null) clearTimeout(entry.timerId);
        reject(new ApiError('Request aborted', { code: 'ABORTED' }));
      };
      if (controller?.signal?.aborted) {
        onAbort();
        return;
      }
      controller?.signal?.addEventListener('abort', onAbort, { once: true });
      entry.timerId = setTimeout(() => {
        entry.timerId = null;
        controller?.signal?.removeEventListener('abort', onAbort);
        resolve();
      }, debounceMs);
    });
  }

  const init = {
    method,
    headers: { Accept: 'application/json' },
    signal: controller ? controller.signal : signal || undefined,
  };
  if (body !== null) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  try {
    const response = await fetchImpl(url, init);
    if (!response.ok) {
      throw await parseErrorResponse(response);
    }
    return await response.json();
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err && err.name === 'AbortError') {
      throw new ApiError('Request aborted', { code: 'ABORTED' });
    }
    const msg = err && err.message ? err.message : 'Network request failed';
    throw new ApiError(msg, { code: 'NETWORK_ERROR' });
  } finally {
    if (channel && pendingChannels.get(channel) === entry) {
      pendingChannels.delete(channel);
    }
  }
}

/** @brief 读取全局元信息与可选同步水位推进。 */
export function fetchMeta({ sync = false, signal = null, channel = 'meta' } = {}) {
  const qs = buildQueryString({ sync: sync ? 1 : 0 });
  return requestJson(`/api/meta${qs}`, { channel, signal });
}

/** @brief 读取当前视口宏观诊断总览。 */
export function fetchOverview({ start = null, end = null, agent_id = null } = {}, options = {}) {
  const qs = buildQueryString({ start, end, agent_id });
  return requestJson(`/api/overview${qs}`, { channel: 'overview', ...options });
}

/** @brief 读取多尺度演化时间轴与可选 Minimap 缩略带。 */
export function fetchTimeline(
  { start, end, agent_id = null, width_px = 1200, include_minimap = 0 } = {},
  options = {},
) {
  const qs = buildQueryString({ start, end, agent_id, width_px, include_minimap });
  return requestJson(`/api/timeline${qs}`, { channel: 'timeline', ...options });
}

/** @brief 读取按像素宽度自适应聚合的身体、胃口与余额曲线。 */
export function fetchSeries({ start, end, agent_id = null, width_px = 1200 } = {}, options = {}) {
  const qs = buildQueryString({ start, end, agent_id, width_px });
  return requestJson(`/api/series${qs}`, { channel: 'series', ...options });
}

/** @brief 读取与时间轴视口同步的分页可读活动流水与业务拒绝记录。 */
export function fetchActivityStream(
  {
    start = null,
    end = null,
    agent_id = null,
    slot = null,
    q = null,
    include_rejected = 1,
    cursor = 0,
    limit = 200,
  } = {},
  options = {},
) {
  const qs = buildQueryString({ start, end, agent_id, slot, q, include_rejected, cursor, limit });
  return requestJson(`/api/activity-stream${qs}`, { channel: 'activity-stream', ...options });
}

/** @brief 读取分页唤醒目录，支持仅筛选异常唤醒。 */
export function fetchWakeups(
  { start = null, end = null, agent_id = null, only_anomalies = 0, cursor = 0, limit = 100 } = {},
  options = {},
) {
  const qs = buildQueryString({ start, end, agent_id, only_anomalies, cursor, limit });
  return requestJson(`/api/wakeups${qs}`, { channel: 'wakeups', ...options });
}

/** @brief 按需水合单次唤醒现场与可选完整七层审计。 */
export function fetchWakeupDetail(wakeupId, { include_full = 0, ...options } = {}) {
  const qs = buildQueryString({ include_full: include_full ? 1 : 0 });
  return requestJson(`/api/wakeup/${encodeURIComponent(wakeupId)}${qs}`, { channel: 'wakeup-detail', ...options });
}

/** @brief 读取窗口内分层回顾、今日计划、个人事务与 MEMORY.md。 */
export function fetchMemories({ start = null, end = null, agent_id = null } = {}, options = {}) {
  const qs = buildQueryString({ start, end, agent_id });
  return requestJson(`/api/memories${qs}`, { channel: 'memories', ...options });
}

/** @brief 读取分页消费流水、订单履约与胃口结论台账。 */
export function fetchCommerce({ start = null, end = null, agent_id = null, cursor = 0, limit = 100 } = {}, options = {}) {
  const qs = buildQueryString({ start, end, agent_id, cursor, limit });
  return requestJson(`/api/commerce${qs}`, { channel: 'commerce', ...options });
}

/** @brief 读取服务端分页事件骨架流。 */
export function fetchEvents(
  { start = null, end = null, agent_id = null, types = null, q = null, cursor = 0, limit = 100 } = {},
  options = {},
) {
  const qs = buildQueryString({ start, end, agent_id, types, q, cursor, limit });
  return requestJson(`/api/events${qs}`, { channel: 'events', ...options });
}

/** @brief 按事件序号水合单条完整事件 JSON。 */
export function fetchEventDetail(seq, options = {}) {
  return requestJson(`/api/event/${encodeURIComponent(seq)}`, { channel: 'event-detail', ...options });
}

/** @brief 执行受控只读 SQL 审计查询。 */
export function postSql({ sql, target = 'index' }, options = {}) {
  return requestJson('/api/sql', { method: 'POST', body: { sql, target }, channel: 'sql', ...options });
}

/** @brief 查询当前数据源加载状态及近期可打开运行清单。 */
export function fetchSources(options = {}) {
  return requestJson('/api/sources', { channel: 'sources', ...options });
}

/** @brief 请求本机查看器服务热切换至指定运行目录或导出目录。 */
export function postOpenSource({ path }, options = {}) {
  return requestJson('/api/open-source', { method: 'POST', body: { path }, channel: 'open-source', ...options });
}
