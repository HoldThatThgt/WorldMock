'use strict';

/** @brief 个人助手咨询索引与展示卡片：按活动整合提问、回复、Fact Guard 核验卡片与子会话轮次。 */
const ViewerAssistant = {};
{
  const state = {
    byActivity: new Map(),
    bySeq: new Map(),
    standaloneReq: new Map(),
    acceptMeta: new Map(),
    resultMeta: new Map(),
    responseMeta: new Map(),
  };

  /** @brief 重置全部个人助手索引状态，换一份导出或清空页面时调用。 */
  function reset() {
    state.byActivity.clear();
    state.bySeq.clear();
    state.standaloneReq.clear();
    state.acceptMeta.clear();
    state.resultMeta.clear();
    state.responseMeta.clear();
  }

  /** @brief 安全解析 JSON 字符串或直接返回已有对象；解析失败写英文错误日志并返回 fallback。 */
  function parseJson(raw, label, fallback = null) {
    if (raw == null) return fallback;
    if (typeof raw !== 'string') return raw;
    try {
      return JSON.parse(raw);
    } catch (error) {
      console.error('Invalid assistant event payload:', label, error.message);
      return fallback;
    }
  }

  /** @brief 取得或初始化某项个人助手活动的汇总记录。 */
  function ensureRecord(aid) {
    if (!state.byActivity.has(aid)) {
      state.byActivity.set(aid, {
        aid,
        appId: null,
        turn: null,
        newChat: null,
        prompt: null,
        status: 'active',
        answer: null,
        requestSeq: null,
        hasCalendarActivity: false,
        subTurns: [],
        extraSeqs: new Set(),
      });
    }
    return state.byActivity.get(aid);
  }

  /** @brief 从活动快照提取个人助手核心字段并合并到汇总记录。 */
  function mergeSnapshot(rec, snapshot) {
    const data = snapshot?.data || {};
    if (data.app_id != null) rec.appId = data.app_id;
    if (data.thread_turn != null) rec.turn = data.thread_turn;
    if (data.new_chat != null) rec.newChat = Boolean(data.new_chat);
    if (data.prompt != null) rec.prompt = data.prompt;
    if (snapshot.status) rec.status = snapshot.status;
    if (data.answer != null) rec.answer = data.answer;
  }

  /** @brief 索引全部 ask_assistant 动作请求，返回 action_id 到请求摘要的映射与未绑定请求列表。 */
  function indexRequests(query) {
    const rows = query(
      "SELECT event_seq AS seq, json_extract(body,'$.action_id') AS actionId, " +
      "json_extract(body,'$.data.request') AS reqJson FROM events " +
      "WHERE json_extract(body,'$.event_type')='action_requested' " +
      "AND json_extract(body,'$.data.tool_name')='ask_assistant' ORDER BY event_seq"
    );
    const byAction = new Map();
    const all = [];
    for (const row of rows) {
      const req = parseJson(row.reqJson, `request#${row.seq}`, {});
      const entry = {seq: row.seq, actionId: row.actionId, req: req && typeof req === 'object' ? req : {}};
      all.push(entry);
      if (row.actionId) byAction.set(row.actionId, entry);
    }
    return {byAction, all};
  }

  /** @brief 把某条活动事件关联到已有或新建的个人助手记录并登记请求与摘要元数据。 */
  function absorbActivityRow(row, snapshot, reqByAction, linkedReqs) {
    const aid = snapshot.activity_id || row.envAid || `(accepted@${row.seq})`;
    const rec = ensureRecord(aid);
    mergeSnapshot(rec, snapshot);
    if (row.type === 'action_accepted' || row.type === 'activity_progress') rec.hasCalendarActivity = true;
    state.bySeq.set(row.seq, aid);
    if (row.actionId && reqByAction.has(row.actionId) && rec.requestSeq == null) {
      const reqEntry = reqByAction.get(row.actionId);
      rec.requestSeq = reqEntry.seq;
      rec.extraSeqs.add(reqEntry.seq);
      state.bySeq.set(reqEntry.seq, aid);
      linkedReqs.add(reqEntry.seq);
    }
    if (row.type === 'action_accepted') {
      state.acceptMeta.set(row.seq, {turn: rec.turn, newChat: rec.newChat});
    } else if (row.type === 'action_result') {
      const snapData = snapshot.data || {};
      state.resultMeta.set(row.seq, {
        status: row.resStatus || snapshot.status,
        appId: snapData.app_id ?? rec.appId,
        turn: snapData.thread_turn ?? rec.turn,
        newChat: snapData.new_chat != null ? Boolean(snapData.new_chat) : rec.newChat,
        prompt: snapData.prompt ?? rec.prompt,
        answer: snapData.answer ?? rec.answer,
      });
      if (row.resStatus && row.resStatus !== 'in_progress') rec.extraSeqs.add(row.seq);
    } else if (row.type === 'environment_event' &&
        (row.envKind === 'activity_concluded' || row.envKind === 'activity_truncated')) {
      rec.extraSeqs.add(row.seq);
    }
  }

  /** @brief 索引受理、进度、结果与生命周期世界事件里的个人助手活动快照。 */
  function indexActivityEvents(query, reqByAction, linkedReqs) {
    const rows = query(
      "SELECT event_seq AS seq, json_extract(body,'$.event_type') AS type, " +
      "json_extract(body,'$.action_id') AS actionId, json_extract(body,'$.activity_id') AS envAid, " +
      "json_extract(body,'$.data.status') AS resStatus, json_extract(body,'$.data.kind') AS envKind, " +
      "json_extract(body,'$.data.activity') AS actJson, " +
      "json_extract(body,'$.data.data.activities') AS actsJson FROM events " +
      "WHERE json_extract(body,'$.event_type') IN " +
      "('action_accepted','activity_progress','action_result','environment_event') " +
      "AND (json_extract(body,'$.data.activity.kind')='assistant' " +
      "OR json_type(body,'$.data.data.activities')='array') ORDER BY event_seq"
    );
    for (const row of rows) {
      const primary = parseJson(row.actJson, `activity#${row.seq}`, null);
      const list = parseJson(row.actsJson, `activities#${row.seq}`, []);
      const snapshots = [];
      if (primary && primary.kind === 'assistant') snapshots.push(primary);
      for (const item of Array.isArray(list) ? list : []) {
        if (item && item.kind === 'assistant' && item.activity_id !== primary?.activity_id) {
          snapshots.push(item);
        }
      }
      for (const snapshot of snapshots) absorbActivityRow(row, snapshot, reqByAction, linkedReqs);
    }
  }

  /** @brief 从响应 JSON 提取本轮工具调用名列表。 */
  function responseTools(resp) {
    const names = [];
    for (const choice of Array.isArray(resp?.choices) ? resp.choices : []) {
      for (const call of Array.isArray(choice?.message?.tool_calls) ? choice.message.tool_calls : []) {
        if (call?.function?.name) names.push(call.function.name);
      }
    }
    return names;
  }

  /** @brief 索引个人助手子会话模型响应，建立 request event_id 到响应摘要的映射。 */
  function indexSubSessionResponses(query) {
    const resRows = query(
      "SELECT event_seq AS seq, json_extract(body,'$.caused_by') AS causes, " +
      "json_extract(body,'$.data.response') AS respJson, json_extract(body,'$.data.error') AS error " +
      "FROM events WHERE json_extract(body,'$.event_type')='model_response' " +
      "AND json_extract(body,'$.data.purpose')='assistant_session' ORDER BY event_seq"
    );
    const byReqId = new Map();
    for (const row of resRows) {
      const resp = parseJson(row.respJson, `response#${row.seq}`, null);
      const tools = responseTools(resp);
      state.responseMeta.set(row.seq, {tools});
      const causes = parseJson(row.causes, `causes#${row.seq}`, []);
      if (Array.isArray(causes) && causes[0]) {
        byReqId.set(causes[0], {seq: row.seq, tools, error: row.error ?? null});
      }
    }
    return byReqId;
  }

  /** @brief 按 caused_by 匹配个人助手子会话模型请求与响应并记入对应活动轨迹。 */
  function indexSubSessions(query, reqByAction, linkedReqs) {
    const reqRows = query(
      "SELECT event_seq AS seq, json_extract(body,'$.event_id') AS id, " +
      "json_extract(body,'$.occurred_at') AS t, json_extract(body,'$.action_id') AS actionId, " +
      "json_extract(body,'$.activity_id') AS aid, " +
      "json_extract(body,'$.data.request.model') AS model FROM events " +
      "WHERE json_extract(body,'$.event_type')='model_request' " +
      "AND json_extract(body,'$.data.purpose')='assistant_session' ORDER BY event_seq"
    );
    const byReqId = indexSubSessionResponses(query);
    for (const row of reqRows) {
      if (!row.aid) continue;
      const rec = ensureRecord(row.aid);
      if (row.actionId && reqByAction.has(row.actionId) && rec.requestSeq == null) {
        const reqEntry = reqByAction.get(row.actionId);
        rec.requestSeq = reqEntry.seq;
        rec.extraSeqs.add(reqEntry.seq);
        state.bySeq.set(reqEntry.seq, row.aid);
        linkedReqs.add(reqEntry.seq);
      }
      const res = row.id ? byReqId.get(row.id) ?? null : null;
      rec.subTurns.push({
        turnIndex: rec.subTurns.length + 1, reqSeq: row.seq, resSeq: res?.seq ?? null,
        t: row.t, model: row.model ?? '', tools: res?.tools ?? [], error: res?.error ?? null,
      });
      rec.extraSeqs.add(row.seq);
      state.bySeq.set(row.seq, row.aid);
      if (res?.seq != null) { rec.extraSeqs.add(res.seq); state.bySeq.set(res.seq, row.aid); }
    }
  }

  /** @brief 从页面索引数据库建立个人助手咨询聚合索引。 */
  function build(query) {
    reset();
    const {byAction, all} = indexRequests(query);
    const linkedReqs = new Set();
    indexActivityEvents(query, byAction, linkedReqs);
    indexSubSessions(query, byAction, linkedReqs);
    for (const item of all) {
      if (linkedReqs.has(item.seq)) continue;
      state.standaloneReq.set(item.seq, {
        app: item.req.app ?? null,
        newChat: item.req.new_chat ?? null,
        prompt: item.req.prompt ?? null,
      });
    }
  }

  /** @brief 格式化轮次与新对话/追问标签；未记录轮次时返回空串。 */
  function turnPhrase(turn, newChat) {
    if (turn == null) return '';
    const mode = newChat == null ? '' : (newChat ? '（新对话）' : '（追问）');
    return `第 ${turn} 轮${mode}`;
  }

  /** @brief 按冻结目录或降级标签解析个人助手应用名称，缺失 appId 时不误报名称缺失。 */
  function appTitle(appId) {
    return appId == null ? '个人助手' : `咨询${ViewerWording.name('app', appId)}`;
  }

  /** @brief 已受理事件摘要末尾追加轮次与模式（仅当事件记录了 thread_turn 时）。 */
  function acceptedSuffix(seq) {
    const meta = state.acceptMeta.get(seq);
    if (!meta || meta.turn == null) return '';
    return ` · ${turnPhrase(meta.turn, meta.newChat)}`;
  }

  /** @brief 动作结果事件摘要末尾追加个人助手咨询结果与回复摘要。 */
  function resultSuffix(seq) {
    const meta = state.resultMeta.get(seq);
    if (!meta) return '';
    const turn = turnPhrase(meta.turn, meta.newChat);
    if (meta.status === 'in_progress') {
      const phrase = ViewerWording.activityPhrase(
        {kind: 'assistant', data: {app_id: meta.appId, prompt: meta.prompt}}, [null], new Map()
      );
      return ` · ${phrase}${turn ? ' · ' + turn : ''}`;
    }
    const head = `${appTitle(meta.appId)}${turn ? '（' + turn + '）' : ''}`;
    if (meta.answer?.reply) {
      const reply = ViewerWording.promptSummary(meta.answer.reply);
      const goodsCount = Array.isArray(meta.answer.goods_rows) ? meta.answer.goods_rows.length : 0;
      const placeCount = Array.isArray(meta.answer.place_rows) ? meta.answer.place_rows.length : 0;
      return ` · ${head} · 回复：${reply}` +
        (goodsCount ? ` · 推荐商品 ${goodsCount} 项` : '') +
        (placeCount ? ` · 推荐地点 ${placeCount} 项` : '');
    }
    return ` · ${head} · 没有答完`;
  }

  /** @brief 个人助手子会话模型响应的时间线标签与调用工具列表。 */
  function responsePrefix(seq) {
    const meta = state.responseMeta.get(seq);
    if (!meta) return null;
    return {
      prefix: '个人助手子会话模型响应',
      suffix: meta.tools.length ? ` · 调用 ${meta.tools.join('、')}` : '',
    };
  }

  /** @brief 返回个人助手活动额外关联的事件序号列表（请求、终态结果、子会话请求与响应）。 */
  function extraSources(aid) {
    const rec = state.byActivity.get(aid);
    return rec ? [...rec.extraSeqs].sort((left, right) => left - right) : [];
  }

  /** @brief 把单件 Fact Guard 核验商品格式化为冻结名称卡片。 */
  function goodsCardHtml(row) {
    const name = row?.goods_id != null ? ViewerWording.name('goods', row.goods_id) : '名称缺失（goods）';
    const price = row?.price_fen != null ? ` · ¥${fmtFen(row.price_fen)}` : '';
    const store = row?.store_id != null ? ` · ${ViewerWording.name('location', row.store_id)}` : '';
    const channel = row?.selling_app_id != null
      ? ` · 经${ViewerWording.name('app', row.selling_app_id)}`
      : (row?.fulfillment === 'pickup' ? ' · 到店' : '');
    const avail = row?.available === false
      ? ` · 不可下单${row.unavailable_reason ? '：' + row.unavailable_reason : ''}`
      : ' · 可下单';
    return `<li>${esc(name + price + store + channel + avail)}</li>`;
  }

  /** @brief 把单个 Fact Guard 核验地点格式化为冻结名称卡片。 */
  function placeCardHtml(row) {
    const name = row?.location_id != null ? ViewerWording.name('location', row.location_id) : '名称缺失（location）';
    const kind = row?.kind ? `（${row.kind}）` : '';
    const hours = Array.isArray(row?.opening_hours) ? row.opening_hours.join('、') : (row?.today_hours || '');
    const open = row?.open_now === false ? '休息中' : '营业中';
    const parts = [name + kind, hours, open].filter(Boolean).join(' · ');
    return `<li>${esc(parts)}</li>`;
  }

  /** @brief 渲染 Fact Guard 核验后的商品与地点推荐卡片区块；都没有时返回空串。 */
  function cardsSectionHtml(answer) {
    const goods = Array.isArray(answer?.goods_rows) ? answer.goods_rows : [];
    const places = Array.isArray(answer?.place_rows) ? answer.place_rows : [];
    if (!goods.length && !places.length) return '';
    const goodsHtml = goods.length
      ? `<div class="assistant-cards"><span class="assistant-sub">核验商品（${goods.length}）</span>` +
        `<ul>${goods.map(goodsCardHtml).join('')}</ul></div>`
      : '';
    const placesHtml = places.length
      ? `<div class="assistant-cards"><span class="assistant-sub">核验地点（${places.length}）</span>` +
        `<ul>${places.map(placeCardHtml).join('')}</ul></div>`
      : '';
    return `<div class="assistant-block"><div class="assistant-label">Fact Guard 核验推荐</div>` +
      `${goodsHtml}${placesHtml}</div>`;
  }

  /** @brief 渲染个人助手子会话各轮工具检索轨迹（仅在活动日历内嵌查看上下文按钮）。 */
  function subTurnsHtml(subTurns, withContextBtn) {
    if (!subTurns.length) return '';
    const items = subTurns.map((turn, idx) => {
      const action = turn.tools.length
        ? `调用 ${turn.tools.join('、')}`
        : (turn.error ? `失败：${turn.error}` : '无工具调用');
      const btn = withContextBtn
        ? ` <button type="button" data-assistant-context="${turn.reqSeq}">查看上下文</button>`
        : '';
      return `<li>第 ${idx + 1} 轮 · ${esc(fmtT(turn.t))} · ${esc(action)}${btn}</li>`;
    }).join('');
    return `<div class="assistant-block"><div class="assistant-label">子会话检索轨迹（共 ${subTurns.length} 轮）</div>` +
      `<ul class="assistant-turns">${items}</ul></div>`;
  }

  /** @brief 渲染完整的个人助手交互卡片（供活动日历选中与时间线展开共用）。 */
  function renderRecordHtml(rec, options) {
    const turn = turnPhrase(rec.turn, rec.newChat);
    const meta = [appTitle(rec.appId), turn, statusLabel(rec.status)].filter(Boolean).join(' · ');
    const promptBlock = rec.prompt != null
      ? `<div class="assistant-block"><div class="assistant-label">提问</div>` +
        `<div class="assistant-text">${esc(rec.prompt)}</div></div>`
      : '';
    let replyBlock = '';
    if (rec.answer?.reply) {
      replyBlock = `<div class="assistant-block"><div class="assistant-label">个人助手回复</div>` +
        `<div class="assistant-text">${esc(rec.answer.reply)}</div></div>`;
    } else if (rec.status === 'active' && rec.appId != null) {
      replyBlock = '<div class="assistant-block"><div class="assistant-label">个人助手回复</div>' +
        '<div class="assistant-empty">等待个人助手回复（尚未结算完成）</div></div>';
    } else if (rec.appId != null) {
      replyBlock = `<div class="assistant-block"><div class="assistant-label">个人助手回复</div>` +
        `<div class="assistant-empty">没有答完（${esc(statusLabel(rec.status))}）</div></div>`;
    }
    const headerBtn = options.withContextBtn && rec.subTurns.length
      ? `<button type="button" data-assistant-context="${rec.subTurns[0].reqSeq}">` +
        `查看子会话上下文（共 ${rec.subTurns.length} 轮）</button>`
      : '';
    return `<div class="assistant-record"><div class="assistant-meta">` +
      `<strong>个人助手交互记录</strong><span>${esc(meta)}</span>${headerBtn}</div>` +
      `${promptBlock}${replyBlock}${cardsSectionHtml(rec.answer)}` +
      `${subTurnsHtml(rec.subTurns, options.withContextBtn)}</div>`;
  }

  /** @brief 为活动日历详情渲染个人助手交互记录面板；非个人助手活动返回空串。 */
  function renderCalendarPanel(aid) {
    const rec = state.byActivity.get(aid);
    return rec ? renderRecordHtml(rec, {withContextBtn: true}) : '';
  }

  /** @brief 为时间线展开区生成个人助手结构化卡片与跳转目标；无关事件返回 null。 */
  function timelineDetail(seq) {
    const aid = state.bySeq.get(seq);
    if (aid) {
      const rec = state.byActivity.get(aid);
      if (!rec) return null;
      return {
        aid,
        hasCalendarActivity: rec.hasCalendarActivity,
        firstContextSeq: rec.subTurns[0]?.reqSeq ?? null,
        html: renderRecordHtml(rec, {withContextBtn: false}),
      };
    }
    const req = state.standaloneReq.get(seq);
    if (!req) return null;
    const mode = req.newChat == null ? '' : (req.newChat ? '新对话' : '追问');
    const meta = ['咨询个人助手', req.app, mode].filter(Boolean).join(' · ');
    const promptBlock = req.prompt != null
      ? `<div class="assistant-block"><div class="assistant-label">提问</div>` +
        `<div class="assistant-text">${esc(req.prompt)}</div></div>`
      : '';
    return {
      aid: null,
      hasCalendarActivity: false,
      firstContextSeq: null,
      html: `<div class="assistant-record"><div class="assistant-meta"><strong>个人助手请求记录</strong>` +
        `<span>${esc(meta)}</span></div>${promptBlock}</div>`,
    };
  }

  Object.assign(ViewerAssistant, {
    build,
    reset,
    acceptedSuffix,
    resultSuffix,
    responsePrefix,
    extraSources,
    renderCalendarPanel,
    timelineDetail,
  });
}
