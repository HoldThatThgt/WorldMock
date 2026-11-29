'use strict';

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const root = path.join(__dirname, '../../..');
/** @brief 读取仓库文本并统一换行，避免 core.autocrlf 工作副本影响解析。 */
const read = relative => readFileSync(path.join(root, relative), 'utf8').replace(/\r\n/g, '\n');
const source = read('tools/run-viewer-context.js');
const fixture = JSON.parse(read('tests/fixtures/viewer-context.json'));
const LAYER_KEYS = ['persona', 'memory', 'todo', 'tool', 'environment', 'progress'];
const LAYER_NAMES = ['人设层', '记忆层', '待办层', '工具层', '环境层', '进度层'];

/** @brief 在独立上下文执行真实解析模块，同时收集解析失败日志。 */
function parser() {
  const errors = [];
  const context = vm.createContext({console: {error: (...args) => errors.push(args.join(' '))}});
  vm.runInContext(source, context, {filename: 'run-viewer-context.js'});
  return {api: vm.runInContext('ViewerContext', context), errors};
}

/** @brief 取夹具中请求的深拷贝。 */
function request(kind = 'action') {
  return JSON.parse(JSON.stringify(fixture[kind]));
}

/** @brief 构造当前只读调用，保留完整原文并验证不会误判为行动请求。 */
function otherRequest() {
  const value = request();
  value.messages[0].content = JSON.stringify({layer: '系统层', role: '依据人物记忆回答问题。', rules: []});
  delete value.tools;
  return value;
}

/** @brief 把请求包成归档 model_request 事件。 */
function event(body = request(), purpose = undefined) {
  const data = {phase: 'request', request: body};
  if (purpose) data.purpose = purpose;
  return {event_type: 'model_request', data};
}

/** @brief 取得某条消息的全部内容块，便于检验原文拼接。 */
function messageBlocks(parsed, index = 1) {
  return parsed.blocks.filter(block => block.messageIndex === index);
}

/** @brief 使用原生对象比较跨上下文返回值，不依赖 VM 原型身份。 */
function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

/** @brief 用给定六层重写首个 user 为紧凑 JSON 数组。 */
function withLayers(layers, base = request()) {
  base.messages[1].content = JSON.stringify(layers);
  return base;
}

/** @brief 解析夹具首个 user 的六层对象。 */
function layers(kind = 'action') {
  return JSON.parse(fixture[kind].messages[1].content);
}

test('genuine current requests have seven layers and eleven offered tools', () => {
  const {api, errors} = parser();
  const parsed = api.parseRequest(event());
  assert.equal(parsed.stage, 'action');
  assert.deepEqual(plain(messageBlocks(parsed).map(block => block.key)), LAYER_KEYS);
  assert.equal(messageBlocks(parsed).map(block => block.text).join(''), request().messages[1].content);
  assert.deepEqual(layers().map(layer => layer.layer), LAYER_NAMES);
  // 现行工具面按请求次序：八个世界请求（含 search_world、continue_activity）、回看、记忆检索与只读参数检索，共十一个；
  // 没有已删除的 start_activity、query_world 与三个 memory_* 工具。
  assert.deepEqual(fixture.action.tools.map(tool => tool.function.name), [
    'start_main_activity', 'start_side_activity', 'search_world', 'continue_activity', 'recall_task_summary',
    'report_status', 'pause_activity', 'conclude_activity', 'revise_day_plan', 'search_memory', 'lookup_targets']);
  assert.equal(fixture.action.tools.length, 11);
  assert.equal(parsed.warnings.length, 0);
  assert.equal(errors.length, 0);
});

test('the current tool layer contains initial callable actions with lossless target drills', () => {
  const {api} = parser();
  const parsed = api.parseRequest(event());
  const tool = parsed.blocks.find(block => block.key === 'tool');
  const groups = tool.value.groups;
  assert.deepEqual([...new Set(groups.map(group => group.action).filter(Boolean))].sort(),
    ['interact', 'sleep', 'travel']);
  // 出行只有 travel 一个动作：同一目的地每种出行方式一行，靠 detail 区分，每个目的地的方式集合相同。
  const methods = new Map();
  for (const group of groups.filter(group => group.action === 'travel')) for (const entry of group.targets) {
    methods.set(entry.name, [...(methods.get(entry.name) ?? []), entry.detail]);
  }
  assert.ok(methods.has('公司'));
  for (const details of methods.values()) assert.deepEqual([...details].sort(), ['公共交通', '打车', '步行', '驾车']);
  const items = plain(api.drillItems(tool));
  const words = {travel: '出行', sleep: '睡觉', purchase: '购买'};
  for (const group of groups) for (const entry of group.targets) {
    const merged = {...group.shared, ...entry, kind:group.kind};
    assert.ok(items.some(item => item.text === JSON.stringify(merged, null, 2)));
    // 带 detail 的行（出行、在地点做事）标签写「目标 · 动作的中文名 · detail · 可用性」，没有 detail 的行不留空位。
    const word = group.action === 'interact' ? {app: '使用', location: '做'}[group.kind] : words[group.action];
    const named = entry.detail == null ? word : `${word} · ${entry.detail}`;
    const state = merged.available ? '可用' : `不可用：${merged.reason}`;
    if (group.action !== null) assert.ok(items.some(item => item.label === `${entry.name} · ${named} · ${state}`),
      `${entry.name} · ${named} · ${state}`);
    assert.equal(Object.hasOwn(group, 'way'), false);
  }
});

/** @brief 生活决策系统层的人物角色原文，取自提示的唯一来源 LIFE_SYSTEM_LAYER，不抄查看器里的那一份。 */
const LIFE_ROLE = /LIFE_SYSTEM_LAYER[^=]*= \{\s*"layer": "系统层",\s*"role": "([^"]+)"/.exec(
  read('src/worldmock/agents/prompt/life_prompt.py'))[1];

/** @brief 现行工具层在提示里的紧凑分组（由真实引擎的观察照抄）：出行每个目的地每种方式一行、在地点做事每个内容单元
 * 一行，都带 detail；睡眠、购买与用内容 app 的动作行没有 detail。驾车一行按余额不足写成不可用。 */
const START_TOOL_LAYER = {layer: '工具层', groups: [
  {kind: 'location', action: 'travel', shared: {state: '全天营业'}, targets: [
    {name: '公司', detail: '步行', available: true, price: '0 元', duration: '约 32 分钟', note: '费力'},
    {name: '公司', detail: '驾车', available: false, reason: "The caller's available balance is below the route fare.",
      price: '5 元', duration: '约 5 分钟', note: '轻松'},
    {name: '公司', detail: '打车', available: true, price: '14 元', duration: '约 5 分钟', note: '轻松'},
    {name: '公司', detail: '公共交通', available: true, price: '2 元', duration: '约 8 分钟', note: '轻松'}]},
  {kind: 'location', action: 'interact', shared: {state: '全天营业', available: true}, targets: [
    {name: '家', detail: '测试闲聊', duration: '约 10 分钟'},
    {name: '家', detail: '测试休息', duration: '约 15 分钟'}]},
  {kind: 'location', action: 'sleep', shared: {state: '全天营业', available: true, note: '现在不欠觉'},
    targets: [{name: '家'}]},
  {kind: 'product', action: 'purchase', shared: {duration: '1–5 分钟', quantity: '1 件'}, targets: [
    {name: '柠檬茶', available: true, price: '12 元', note: '运费5 元，预计01月05日 08:18到达'}]},
  {kind: 'app', action: 'interact', shared: {available: true}, targets: [
    {name: '哔哩哔哩', duration: '每条约 5 分钟–约 40 分钟'}]},
], callable_index: {}};

/** @brief 不读录制夹具，按七层合同内联构造一个现行行动请求：系统层、按最终层序的六个用户层（工具层在第 4 位）与含两个
 * 开始工具的工具数组。 */
function inlineRequest(toolLayer) {
  const userLayers = LAYER_NAMES.map(layer => (layer === toolLayer.layer ? toolLayer : {layer}));
  return {model: 'test-model', messages: [
    {role: 'system', content: JSON.stringify({layer: '系统层', role: LIFE_ROLE, rules: []})},
    {role: 'user', content: JSON.stringify(userLayers)}],
  tools: ['start_main_activity', 'start_side_activity', 'conclude_activity'].map(
    name => ({type: 'function', function: {name}}))};
}

test('tool layer drill-down writes action names in Chinese and keeps categories and raw JSON', () => {
  const {api, errors} = parser();
  const original = inlineRequest(START_TOOL_LAYER);
  const parsed = api.parseRequest(event(original));
  assert.equal(parsed.stage, 'action');
  assert.equal(parsed.warnings.length, 0);
  assert.deepEqual(plain(messageBlocks(parsed).map(block => block.key)), LAYER_KEYS);
  assert.equal(messageBlocks(parsed).map(block => block.text).join(''), original.messages[1].content);
  const tool = parsed.blocks.find(block => block.key === 'tool');
  const items = plain(api.drillItems(tool));
  // 每个分组行先给目标一项（类别保持原文），再给它的动作一项：动作名换成中文，interact 在 location 下是「做」、在 app 下是
  // 「使用」；带 detail 的行写「目标 · 动作 · detail · 可用性」，没有 detail 的行不留空位。
  assert.deepEqual(items.map(item => item.label), [
    '公司（location）', '公司 · 出行 · 步行 · 可用',
    '公司（location）', "公司 · 出行 · 驾车 · 不可用：The caller's available balance is below the route fare.",
    '公司（location）', '公司 · 出行 · 打车 · 可用',
    '公司（location）', '公司 · 出行 · 公共交通 · 可用',
    '家（location）', '家 · 做 · 测试闲聊 · 可用',
    '家（location）', '家 · 做 · 测试休息 · 可用',
    '家（location）', '家 · 睡觉 · 可用',
    '柠檬茶（product）', '柠檬茶 · 购买 · 可用',
    '哔哩哔哩（app）', '哔哩哔哩 · 使用 · 可用',
  ]);
  // 同一目的地的四行出行只靠 detail 区分；下钻正文无损：原始 JSON，动作在前（英文原值），其后是分组共有字段、本行字段与类别。
  const text = label => JSON.parse(items.find(item => item.label === label).text);
  assert.deepEqual(text('公司 · 出行 · 公共交通 · 可用'), {action: 'travel', state: '全天营业', name: '公司',
    detail: '公共交通', available: true, price: '2 元', duration: '约 8 分钟', note: '轻松', kind: 'location'});
  assert.deepEqual(text('家 · 做 · 测试休息 · 可用'), {action: 'interact', state: '全天营业', available: true,
    name: '家', detail: '测试休息', duration: '约 15 分钟', kind: 'location'});
  assert.deepEqual(text('家 · 睡觉 · 可用'), {action: 'sleep', state: '全天营业', available: true,
    note: '现在不欠觉', name: '家', kind: 'location'});
  assert.deepEqual(text('哔哩哔哩 · 使用 · 可用'), {action: 'interact', available: true, name: '哔哩哔哩',
    duration: '每条约 5 分钟–约 40 分钟', kind: 'app'});
  assert.deepEqual(text('公司（location）'), {state: '全天营业', name: '公司', detail: '步行', available: true,
    price: '0 元', duration: '约 32 分钟', note: '费力', kind: 'location'});
  for (const item of items) {
    assert.doesNotMatch(item.label, /undefined|null| ·  · | · (interact|travel|sleep|purchase) · /);
  }
  // 动作的中文表只有这一张：页面的动作请求行经 ViewerContext 用同一个取词函数，工具层没有行的查询也在表里；
  // 表里没有的动作照原值。
  const pairs = [['interact', 'app'], ['interact', 'location'], ['travel', 'location'], ['sleep', 'location'],
    ['purchase', 'product'], ['purchase', 'app'], ['search', 'app'], ['assistant', 'app'], ['unknown', 'app']];
  assert.deepEqual(pairs.map(([action, kind]) => api.actionWord(action, kind)),
    ['使用', '做', '出行', '睡觉', '购买', '购买', '搜索', '咨询', 'unknown']);
  assert.equal(errors.length, 0);
});

test('current progress records keep source facts', () => {
  const {api} = parser();
  const values = layers();
  values[5].events = [
    {occurred_at:'2026-01-05T08:00:00+08:00', type:'tool_call', tool:'start_side_activity',
      request:{action:'interact', target:['哔哩哔哩'], prefer:null}, result:{status:'in_progress'}},
    {occurred_at:'2026-01-05T08:05:00+08:00', type:'app_push', app:'抖音', title:'测试实况', summary:'测试摘要。'},
    {occurred_at:'2026-01-05T08:10:00+08:00', type:'errand_completed', errand:'买牛奶'},
  ];
  const block = api.parseRequest(event(withLayers(values))).blocks.find(row => row.key === 'progress');
  const items = plain(api.drillItems(block));
  // 每条记录一项：标签是「时刻 · 类型 · 主体」，正文是这条记录的原始 JSON；记录不带 self_note，标签与正文都不另加说明。
  assert.deepEqual(items.map(item => item.label), [
    '2026-01-05T08:00:00+08:00 · tool_call · start_side_activity',
    '2026-01-05T08:05:00+08:00 · app_push · 抖音',
    '2026-01-05T08:10:00+08:00 · errand_completed · 买牛奶']);
  assert.deepEqual(items.map(item => item.text), values[5].events.map(record => JSON.stringify(record, null, 2)));
  for (const item of items) assert.doesNotMatch(item.label + item.text, /self_note|未经核验/);
});

test('other requests retain every complete message', () => {
  const {api} = parser();
  const original = otherRequest();
  const parsed = api.parseRequest(event(original));
  assert.equal(parsed.stage, 'other');
  assert.ok(parsed.blocks.some(block => block.text === original.messages[1].content));
  assert.equal(parsed.toolChars, 0);
});

test('nested brackets and escaped quotes never change lossless layer boundaries', () => {
  const {api} = parser();
  const values = layers();
  values[1].今天 = [{时刻:'08:00', 类别:'生活', 核验:['名字 [a,b] 与 \"引号\"'], 自述:['…']}];
  const original = withLayers(values);
  const parsed = api.parseRequest(event(original));
  assert.deepEqual(plain(messageBlocks(parsed).map(block => block.key)), LAYER_KEYS);
  assert.equal(messageBlocks(parsed).map(block => block.text).join(''), original.messages[1].content);
});

test('malformed layers stay complete with an explicit parse warning', () => {
  for (const content of ['broken JSON', '[{"layer":"工具层"}]', ' '+request().messages[1].content]) {
    const {api, errors} = parser();
    const original = request();
    original.messages[1].content = content;
    const parsed = api.parseRequest(event(original));
    assert.ok(parsed.blocks.some(block => block.text === content));
    assert.ok(parsed.warnings.length > 0);
    assert.ok(errors.length > 0);
  }
});

test('the first user may follow an additional assistant message', () => {
  const {api} = parser();
  const original = request();
  original.messages.splice(1, 0, {role:'assistant',content:'追加原文'});
  const parsed = api.parseRequest(event(original));
  assert.deepEqual(plain(messageBlocks(parsed, 2).map(block => block.key)), LAYER_KEYS);
  assert.ok(parsed.blocks.some(block => block.text.includes('追加原文')));
});

test('empty tools are visible while absent tools produce no placeholder', () => {
  const {api} = parser();
  const empty = api.parseRequest(event({...request(), tools:[]}));
  assert.equal(empty.toolChars, 2);
  assert.equal(empty.blocks.at(-1).text, '[]');
  const absent = request();
  delete absent.tools;
  assert.equal(api.parseRequest(event(absent)).toolChars, 0);
});

test('archived messages with invalid envelopes are displayed with an error', () => {
  const {api, errors} = parser();
  const original = event({messages:null, tools:[]});
  const parsed = api.parseRequest(original);
  assert.equal(parsed.blocks[0].text, JSON.stringify(original));
  assert.equal(parsed.warnings.length, 1);
  assert.equal(errors.length, 1);
});

test('sandbox turns retain exact archived assistant and tool messages without continuation flag', () => {
  const {api, errors} = parser();
  const original = request();
  original.messages.push(
    {role: 'assistant', content: '', reasoning_content: '先查一下。',
      tool_calls: [{id: 'call-1', type: 'function', function: {name: 'search_world', arguments: '{"query":"咖啡"}'}}]},
    {role: 'tool', tool_call_id: 'call-1', content: '{"result":{"status":"suspended"}}'},
  );
  const parsed = api.parseRequest(event(original));
  assert.equal(Object.hasOwn(parsed, 'continuation'), false);
  const extras = parsed.blocks.filter(block => block.messageIndex >= 2);
  assert.deepEqual(plain(extras.map(block => `${block.role}:${block.key}`)), ['assistant:message', 'tool:message']);
  assert.equal(errors.length, 0);
});

test('search_session requests classify as search_session and preserve multi-turn messages cleanly', () => {
  const {api, errors} = parser();
  const searchReq = {
    model: 'deepseek-chat',
    messages: [
      {role: 'system', content: '你是搜索子会话助手，通过目录工具寻找匹配的真实商品和地点。'},
      {role: 'user', content: '{"query": "咖啡", "prefer": null}'},
      {role: 'assistant', content: '',
        tool_calls: [{id: 's-1', type: 'function', function: {name: 'search_goods', arguments: '{"query":"咖啡"}'}}]},
      {role: 'tool', tool_call_id: 's-1', content: '{"rows":[]}'},
    ],
    tools: [{type: 'function', function: {name: 'search_goods'}}],
  };
  const parsed = api.parseRequest(event(searchReq, 'search_session'));
  assert.equal(parsed.stage, 'search_session');
  assert.equal(parsed.stageLabel, '搜索子会话');
  assert.equal(parsed.warnings.length, 0);
  assert.equal(errors.length, 0);
  assert.equal(parsed.blocks[0].rule, 'search_session');
  assert.deepEqual(plain(parsed.blocks.slice(0, 4).map(block => block.role)), ['system', 'user', 'assistant', 'tool']);
});

test('assistant_session requests classify as assistant_session and preserve multi-turn messages cleanly', () => {
  const {api, errors} = parser();
  const assistantReq = {
    model: 'test-gpt-assistant',
    messages: [
      {role: 'system', content: '你是人物手机上的个人助手应用 ChatGPT。'},
      {role: 'user', content: '{"current_prompt":"今天中午吃什么？","prior_turns":[]}'},
      {role: 'assistant', content: '', reasoning_content: '先查一下近期饮食足迹。',
        tool_calls: [{id: 'a-1', type: 'function',
          function: {name: 'query_memories', arguments: '{"category":"饮食","time":"今天","keyword":null}'}}]},
      {role: 'tool', tool_call_id: 'a-1', content: '{"结果":[]}'},
    ],
    tools: [{type: 'function', function: {name: 'query_memories'}}],
  };
  const parsed = api.parseRequest(event(assistantReq, 'assistant_session'));
  assert.equal(parsed.stage, 'assistant_session');
  assert.equal(parsed.stageLabel, '个人助手子会话');
  assert.equal(parsed.warnings.length, 0);
  assert.equal(errors.length, 0);
  assert.equal(parsed.blocks[0].rule, 'assistant_session');
  assert.deepEqual(plain(parsed.blocks.slice(0, 4).map(block => block.role)), ['system', 'user', 'assistant', 'tool']);
});

test('Unicode character accounting includes each whole message and the tools once', () => {
  const {api} = parser();
  const original = request();
  const parsed = api.parseRequest(event(original));
  const counted = parsed.blocks.filter(block => block.key !== 'tools').reduce(
    (sum,block) => sum + Array.from(block.text).length, 0);
  assert.equal(parsed.messageChars, counted);
  assert.equal(parsed.toolChars, Array.from(JSON.stringify(original.tools)).length);
});

test('rule texts describe the day session, layered memory, digests, search_session, assistant_session and tools', () => {
  const {api} = parser();
  const {rules} = api;
  assert.ok(rules.memory.fill.includes('折叠摘要'), rules.memory.fill);
  assert.ok(!rules.memory.fill.includes('14,000 字'));
  assert.ok(Object.hasOwn(rules, 'digest'));
  assert.ok(Object.hasOwn(rules, 'search_session'));
  assert.ok(Object.hasOwn(rules, 'assistant_session'));
  assert.equal(Object.hasOwn(rules, 'reflection'), false);
  assert.ok(rules.tools.fill.includes('共十一个') && rules.tools.fill.includes('ask_assistant 共十二个'), rules.tools.fill);
  assert.ok(rules.tool.fill.includes('工具层.gate'), rules.tool.fill);
  assert.ok(!rules.persona.steps.some(step => step.join('').includes('看法偏好')));
  assert.ok(!rules.progress.steps.some(step => step.join('').includes('self_note')));
});

test('toolItems renders top-level gate when present without breaking legacy layers', () => {
  const {api} = parser();
  const layerWithGate = {
    layer: '工具层',
    gate: {main_slot_busy: false, side_slot_busy: false, sleeping: false, in_transit: false, pending_conclusions: []},
    groups: [],
  };
  const items = plain(api.drillItems({interpretation: 'layer', key: 'tool', value: layerWithGate}));
  assert.equal(items.length, 1);
  assert.equal(items[0].label, '工具层门禁 · gate');
  assert.deepEqual(JSON.parse(items[0].text), layerWithGate.gate);
});

test('context descriptions name the current modules', () => {
  const {api} = parser();
  const rules = plain(api.rules);
  assert.equal(rules.tools.source, 'src/worldmock/agents/life_agent.py · 原生工具；'
    + 'src/worldmock/agents/prompt/life_prompt.py · TOOL_DESCRIPTIONS');
  assert.equal(rules.message.source, 'src/worldmock/agents/protocol/agent_loop.py · AgentLoop.run；'
    + 'src/worldmock/agents/life_agent.py · decide_wakeup');
  assert.equal(rules.search_session.source, 'src/worldmock/agents/search/search_session.py · SearchSessionRunner；'
    + 'src/worldmock/simulation_engine/activities/search/search_catalog.py');
  assert.equal(rules.assistant_session.source,
    'src/worldmock/agents/assistant/assistant_session.py · AssistantSessionRunner；'
    + 'src/worldmock/simulation_engine/activities/assistant/assistant_context.py');
  assert.equal(rules.memory_view.source, 'src/worldmock/agents/memory/life_memory.py · render_memory_view、save_step');
  assert.equal(rules.memory_view.fill,
    '工作区 MEMORY.md 由身份、至多五条已核验经历和恒为「暂无人物自述。」的自述段组成，最多四千字符。');
  assert.deepEqual(rules.memory_view.steps[0], ['每步重写', '根据当前身份与事实窗口重新生成视图。']);
  assert.deepEqual(rules.memory_view.steps[2], ['范围区别', '文件四千字符预算不是整个请求的容量。']);
});

test('comparison finds equal length edits, additions and removed blocks', () => {
  const {api} = parser();
  const before = api.parseRequest(event());
  const values = layers();
  values[4].weather = '晴天';
  const after = api.parseRequest(event(withLayers(values)));
  const compared = plain(api.compare(after.blocks, before.blocks));
  assert.equal(compared.find(block => block.key === 'environment').status, 'changed');
  assert.equal(compared.find(block => block.key === 'tool').status, 'unchanged');
  const removed = plain(api.compare(after.blocks.slice(1), before.blocks));
  assert.ok(removed.some(block => block.status === 'removed'));
  for (const block of after.blocks) if (block.rule) assert.ok(api.rules[block.rule]);
});
