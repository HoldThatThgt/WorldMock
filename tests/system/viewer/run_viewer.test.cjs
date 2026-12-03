'use strict';

const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {CASES, ROOT, RUN_ID, epoch, viewer, event, droppedFile, fileHandle, directoryHandle, frozenCatalog, withCatalog,
  runManifest, runDirectory, assetFiles, tableRows, targets, exportRun, eventsFile, Database} =
  require('./run_viewer_harness.cjs');

/** @brief 使用真实冻结的当前行动与续接请求，不重写提示结构。 */
function contextRequest(kind = 'action') {
  const fixture = JSON.parse(readFileSync(path.join(__dirname, '../../fixtures/viewer-context.json'), 'utf8'));
  return fixture[kind];
}

/** @brief 构造实际事件形状，并故意复用调用标记以验证因果关联。 */
function contextEvent(id, request, agent = 1, extra = {}) {
  return event('model_request', {request, call_id:'reused-call', attempt:1},
    {event_id:id, agent_id:agent, wakeup_id:'wakeup-' + id, ...extra});
}

/** @brief 构造不属于人物行动的当前调用，验证原文保持未解析。 */
function otherRequest() {
  const request = contextRequest();
  request.messages[0].content = JSON.stringify({layer:'系统层', role:'依据人物记忆回答问题。', rules:[]});
  delete request.tools;
  return request;
}

test('context reads current seven-layer actions, search_session calls and complete other requests', async () => {
  const actionReq = contextRequest();
  actionReq.messages.push(
    {role:'assistant', content:'', reasoning_content:'先看下咖啡。',
      tool_calls:[{id:'call-s1', type:'function', function:{name:'search_world', arguments:'{"query":"咖啡"}'}}]},
    {role:'tool', tool_call_id:'call-s1', content:'{"result":{"status":"suspended"}}'},
  );
  const searchReq = {model:'deepseek-chat', messages:[
    {role:'system', content:'你是搜索子会话助手，通过目录工具寻找匹配的真实商品和地点。'},
    {role:'user', content:'{"query":"咖啡"}'},
  ], tools:[{type:'function', function:{name:'search_goods'}}]};
  const app = await viewer([
    contextEvent('other', otherRequest()),
    contextEvent('action', actionReq),
    event('model_request', {phase:'request', purpose:'search_session', call_id:'search-call', attempt:1,
      request:searchReq}, {event_id:'search-1', agent_id:1, wakeup_id:'wakeup-action', activity_id:'look-1'}),
  ]);
  try {
    const items = app.run('ContextView.index()');
    assert.deepEqual(Array.from(items, item => item.stage), ['other', 'action', 'search_session']);
    assert.equal(items[0].label, '其他调用·未解析');
    assert.equal(items[1].wakeup, 'wakeup-action');
    assert.equal(items[2].activity, 'look-1');
    assert.equal(app.state.bodyCache.size, 0, 'Index must not load complete requests');
    const model = await app.run('ContextView.read(2)');
    assert.deepEqual(Array.from(model.current.blocks.filter(block => block.role === 'user'), block => block.key),
      ['persona', 'memory', 'todo', 'tool', 'environment', 'progress']);
    assert.ok(model.current.blocks.some(block => block.key === 'tools'));
    assert.equal(model.current.warnings.length, 0);
    const user = model.current.blocks.filter(block => block.role === 'user').map(block => block.text).join('');
    assert.equal(user, contextRequest().messages[1].content);
    await app.run('ContextView.select(2)');
    const html = app.get('#ctx-body').innerHTML;
    assert.ok(html.includes('结构与填充'));
    assert.ok(html.includes('层切片'));
    assert.ok(html.includes('按顶层数组无损切片'));
    assert.ok(html.includes('「自述」与「回顾」未经核验'));
    assert.ok(!html.includes('self_note'));
    assert.ok(html.includes('完整请求消息与工具'));
    assert.ok(!html.includes('形成自述'));
    assert.deepEqual(Array.from(model.current.blocks.filter(block => block.messageIndex > 1),
      block => `${block.role}:${block.key}`), ['assistant:message', 'tool:message']);
    await app.run('ContextView.select(3)');
    const searchHtml = app.get('#ctx-body').innerHTML;
    assert.ok(searchHtml.includes('LLM Search Session 多轮目录检索'));
    assert.ok(searchHtml.includes('LLM Search Session 内部轨迹（活动 look-1 · 共 1 轮）'));
    await app.run('ContextView.select(1)');
    assert.ok(app.get('#ctx-body').innerHTML.includes('未解析'));
    assert.equal((await app.run('ContextView.read(1)')).current.blocks.find(block => block.role === 'user').text,
      otherRequest().messages[1].content);
    assert.deepEqual(app.errors, Array(2).fill(
      'Context message 1 was not segmented: the seven-layer contract was not matched.'));
  } finally { app.close(); }
});

test('search_session multi-turn requests group by activity_id and preserve linked reasoning and token usage', async () => {
  const searchTurn1 = {model:'deepseek-chat', messages:[
    {role:'system', content:'你是搜索子会话助手，通过目录工具寻找匹配的真实商品和地点。'},
    {role:'user', content:'{"query":"咖啡"}'},
  ], tools:[{type:'function', function:{name:'search_goods'}}]};
  const searchTurn2 = {model:'deepseek-chat', messages:[
    ...searchTurn1.messages,
    {role:'assistant', content:'', reasoning_content:'先检索咖啡商品。',
      tool_calls:[{id:'s-1', type:'function', function:{name:'search_goods', arguments:'{"query":"咖啡"}'}}]},
    {role:'tool', tool_call_id:'s-1', content:'{"rows":[]}'},
  ], tools:searchTurn1.tools};
  const response = {choices:[{message:{content:'', reasoning_content:'先检索咖啡商品。',
    tool_calls:searchTurn2.messages[2].tool_calls}}],
  usage:{prompt_tokens:900, prompt_cache_hit_tokens:640, prompt_cache_miss_tokens:260, completion_tokens:80,
    completion_tokens_details:{reasoning_tokens:55}}};
  const app = await viewer([
    event('model_request', {phase:'request', purpose:'search_session', call_id:'c-1', attempt:1,
      request:searchTurn1}, {event_id:'s-head', wakeup_id:'wakeup-a', activity_id:'look-1'}),
    event('model_response', {phase:'response', purpose:'search_session', call_id:'c-1', response},
      {caused_by:['s-head'], wakeup_id:'wakeup-a', activity_id:'look-1'}),
    event('model_request', {phase:'request', purpose:'search_session', call_id:'c-2', attempt:1,
      request:searchTurn2}, {event_id:'s-next', wakeup_id:'wakeup-a', activity_id:'look-1'}),
  ]);
  try {
    const model = await app.run('ContextView.read(3)');
    assert.equal(model.current.stage, 'search_session');
    assert.equal(Object.hasOwn(model.current, 'continuation'), false);
    assert.equal(model.sessionItems.length, 2);
    assert.equal(model.previous.seq, 1);
    await app.run('ContextView.select(3)');
    const html = app.get('#ctx-body').innerHTML;
    assert.ok(html.includes('LLM Search Session 内部轨迹（活动 look-1 · 共 2 轮）'));
    assert.ok(html.includes('所属唤醒：wakeup-a · 归属活动：look-1'));
    await app.get('button:message:0:system').onclick();
    assert.ok(app.get('#ctx-body').innerHTML.includes('search_goods'));
    await app.run('ContextView.select(1)');
    const output = app.get('#ctx-body').innerHTML;
    assert.ok(output.includes('本次思考原文') && output.includes('先检索咖啡商品。'));
    assert.ok(output.includes('&quot;cache_hit_tokens&quot;: 640'));
    assert.ok(output.includes('&quot;reasoning_tokens&quot;: 55'));
    assert.equal(app.errors.length, 0, app.errors.join('\n'));
  } finally { app.close(); }
});

test('context response matching follows caused_by across interleaved agents and reused call identifiers', async () => {
  const request = contextRequest();
  const app = await viewer([
    contextEvent('request-one', request), contextEvent('request-two', request, 2),
    event('model_response', {call_id:'reused-call', response:{choices:[{message:{content:'second'}}]}},
      {agent_id:2, caused_by:['request-two']}),
    event('model_response', {call_id:'reused-call', response:{choices:[{message:{content:'first'}}],
      usage:{prompt_tokens:123}}}, {caused_by:['request-one']}),
    contextEvent('no-response', request),
  ]);
  try {
    assert.equal((await app.run('ContextView.read(1)')).response.seq, 4);
    assert.equal((await app.run('ContextView.read(2)')).response.seq, 3);
    assert.equal((await app.run('ContextView.read(5)')).response, null);
    await app.run('ContextView.select(1)');
    assert.ok(app.get('#ctx-body').innerHTML.includes('123'));
    assert.ok(!app.get('#ctx-body').innerHTML.includes('&quot;second&quot;'));
    await app.run('ContextView.select(5)');
    assert.ok(app.get('#ctx-body').innerHTML.includes('该请求尚无关联响应记录'));
  } finally { app.close(); }
});

test('context comparison uses same agent and stage, detects same-length edits and never crosses runs', async () => {
  const original = contextRequest();
  const changed = contextRequest();
  assert.ok(changed.messages[1].content.includes('小雨'));
  changed.messages[1].content = changed.messages[1].content.replace('小雨', '晴天');
  assert.equal(changed.messages[1].content.length, original.messages[1].content.length);
  const app = await viewer([
    contextEvent('first', original), contextEvent('other-agent', changed, 2),
    contextEvent('other', otherRequest()), contextEvent('later', changed),
  ]);
  try {
    const model = await app.run('ContextView.read(4)');
    assert.equal(model.previous.seq, 1);
    assert.ok(model.changes.some(row => row.key === 'environment' && row.status === 'changed' && row.delta === 0));
    assert.ok(model.changes.some(row => row.key === 'tool' && row.status === 'unchanged'));
    await app.run('ContextView.select(4)');
    app.get('#agent-filter').value = '2';
    const filtered = await app.context();
    assert.ok(filtered.includes('事件 2'));
    assert.ok(!filtered.includes('事件 4'));
    await app.reload([contextEvent('new-run', otherRequest(), 2)]);
    assert.equal(app.run('ContextView.index().length'), 1);
    assert.equal((await app.run('ContextView.read(1)')).before, null);
    assert.ok(!(await app.context()).includes('事件 4'));
  } finally { app.close(); }
});

test('context preserves unparsed inputs and escapes recorded HTML including failed responses', async () => {
  const request = {messages:[{role:'user',content:'<img src=x onerror=alert(1)>😀\n\nwhole input'}]};
  const app = await viewer([
    contextEvent('generic', request),
    event('model_response', {phase:'failure', error:'Transport failed <script>bad()</script>', response:null},
      {caused_by:['generic']}),
  ]);
  try {
    const html = await app.context();
    assert.ok(html.includes('&lt;img'));
    assert.ok(html.includes('whole input'));
    assert.ok(!html.includes('<img src=x'));
    assert.ok(html.includes('Transport failed &lt;script&gt;'));
    assert.ok(html.includes('Unicode'));
  } finally { app.close(); }
});

test('context navigation, stage filter and all rule paths are available through the actual view', async () => {
  const app = await viewer([contextEvent('action', contextRequest())]);
  try {
    await app.run('var contextTimelineRow = document.createElement("div"); toggleDetail(contextTimelineRow, 1)');
    assert.equal(app.run('contextTimelineRow.nextElementSibling.children[0].textContent'), '查看上下文');
    await app.run('contextTimelineRow.nextElementSibling.children[0].onclick()');
    assert.equal(app.state.view, 'context');
    assert.ok(app.get('#ctx-body').innerHTML.includes('系统层与六层输入 → 世界请求或挂起搜索'));
    await app.get('#ctx-view').onchange({target:{value:'growth'}});
    const growth = app.get('#ctx-body').innerHTML;
    assert.ok(growth.includes('ctx-rule'));
    assert.ok(growth.includes('当前源码规则'));
    // 「增长与退出」随个人事务与工作安排规格修订的规则文字逐条在真实页面里可查看（页面一次显示所选的一条规则）。
    for (const [rule, sentence] of [['todo', '未完成的个人事务取自人物状态，跨零点保留'],
      ['environment', 'duty 由场景工作安排与世界时钟求值，今日计划改不了它'],
      ['environment', '日期例外改了这一天上不上班时，duty 的 note 写一句说明'],
      ['environment', 'tomorrow 写下一个本地日的日期、星期和那天是工作日还是休息日'],
      ['progress', '事务提醒到点（errand_reminder）与环境确认办成（errand_completed）两种记录只写事务名称，' +
        '由人物可见的事务事件派生；办成同时在记忆层「今天」的核验里写成「办成「事务名」」。'],
      ['tools', '同一运行的所有决策回合与截断重试保持恒定工具定义（十一或十二个）与恒定思考开关，不删减只读工具以保护前缀缓存。'],
      ['assistant_session', '只读记忆、近期足迹与同城目录工具检索真实世界事实，最后由 submit_assistant_reply 提交正文及推荐商品/地点身份。']]) {
      await app.get('#ctx-rule').onchange({target: {value: rule}});
      assert.ok(app.get('#ctx-body').innerHTML.includes(sentence), sentence);
    }
    // 分层记忆的三步说明逐字可查看：记忆层的「折叠摘要」、进度层的「已发布界」与回顾的「校验重试」。
    for (const [rule, label, sentence] of [
      ['memory', '折叠摘要', '触发日内 Compaction 时依据已提交事件与被折叠的今天条目确定性生成可选「折叠摘要」键，零额外模型调用。'],
      ['progress', '已发布界', '下界是上一次唤醒的提交，且不早于本地零点；在它之前已经了结的事在记忆层「今天」里。'],
      ['digest', '校验重试', '输出被截断、参数不合格式，或正文为空、超过字数上限、依据为空或不属于这一类时附英文错误重试，' +
        '至多 reflection_validation_max_retries 次；用尽时没通过的类记为 null 并写进 fallback，运行不失败。']]) {
      await app.get('#ctx-rule').onchange({target: {value: rule}});
      const html = app.get('#ctx-body').innerHTML;
      assert.ok(html.includes(`<span>${label}</span>`) && html.includes(`<span>${sentence}</span>`), `${rule} · ${label}`);
    }
    // 回顾的「填入」逐字等于「行为」八的表：日记式的日回顾，字数上限是 250、800、2000（第五批裁定把日回顾提到 250）。
    assert.equal(app.run('ViewerContext.rules.digest.fill'),
      '零点由模型把前一天每类的今天条目写成一段日记式的日回顾（要紧的事和当时的感受，时间只说早上、中午、下午、晚上），' +
      '每类至多 250 字；每月第一个零点把上个月的日回顾写成月回顾，每类至多 800 字；' +
      '每年第一个零点把上一年的月回顾写成年回顾，每类至多 2000 字。');
    assert.equal(app.get('#ctx-prev').disabled, true);
    assert.equal(app.get('#ctx-next').disabled, true);
    await app.get('#ctx-stage').onchange({target:{value:'other'}});
    assert.ok(app.get('#ctx-body').innerHTML.includes('没有匹配的模型请求'));
    assert.ok(!app.get('#ctx-body').innerHTML.includes('形成自述'));
    assert.equal(app.errors.length, 0, app.errors.join('\n'));
  } finally { app.close(); }
});

test('context drills into current tools and progress records', async () => {
  const request = contextRequest();
  const values = JSON.parse(request.messages[1].content);
  values[5].events = [{occurred_at:'2026-01-05T08:00:00+08:00', type:'tool_call',
    tool:'start_side_activity', request:{action:'interact', target:['哔哩哔哩'], prefer:null},
    result:{status:'in_progress'}}];
  request.messages[1].content = JSON.stringify(values);
  const app = await viewer([contextEvent('current', request)]);
  try {
    await app.context();
    await app.get('button:message:1:tool').onclick();
    const options = app.get('#ctx-item').innerHTML;
    // 目标类别保持原文，动作名换成中文：用内容 app 是「使用」，在地点做事是「做」。没有内容的购物 app（美团）只用于下单和
    // 查询，不再是 app 目标行。
    assert.ok(options.includes('哔哩哔哩（app）'));
    assert.ok(options.includes('哔哩哔哩 · 使用 · 可用'));
    assert.ok(!options.includes('美团（app）'));
    // 录制的工具层里出行只有 travel 一个动作，同一目的地的各行靠出行方式的名称区分；四个旧出行动作不再出现。
    for (const method of ['步行', '公共交通', '驾车', '打车']) {
      assert.ok(options.includes(`公司 · 出行 · ${method} · 可用`), method);
    }
    assert.ok(options.includes('家 · 做 · 测试休息 · 可用'));
    assert.ok(options.includes('家 · 睡觉 · 可用'));
    assert.doesNotMatch(options, / · (walk|drive|take_bus|take_taxi|interact|travel|sleep|purchase) · /);
    assert.ok(!options.includes('：进行'));
    await app.get('button:message:1:progress').onclick();
    // 进度层记录不带 self_note：下钻标签是「时刻 · 类型 · 主体」，正文是记录的原始 JSON。
    const records = app.get('#ctx-item');
    assert.ok(records.innerHTML.includes('2026-01-05T08:00:00+08:00 · tool_call · start_side_activity'));
    assert.ok(!records.innerHTML.includes('self_note'));
    records.value = '0';
    records.onchange();
    assert.equal(app.get('#ctx-raw').textContent, JSON.stringify(values[5].events[0], null, 2));
    // 工具定义块的说明按现行工具面计数：八个世界请求（含 search_world、continue_activity）、参数检索、回看与记忆检索，共十一个。
    assert.equal(request.tools.length, 11);
    assert.deepEqual(request.tools.map(tool => tool.function.name), ['start_main_activity', 'start_side_activity',
      'search_world', 'continue_activity', 'recall_task_summary', 'report_status', 'pause_activity',
      'conclude_activity', 'revise_day_plan', 'search_memory', 'lookup_targets']);
    await app.get('button:tools').onclick();
    const filled = app.get('#ctx-body').innerHTML;
    assert.ok(filled.includes('<dt>填入</dt><dd>未配置个人助手应用时含八个世界请求工具（两个开始工具、continue_activity、search_world、' +
      '三个活动控制工具与计划修订）、lookup_targets、recall_task_summary 与 search_memory 共十一个；' +
      '配置个人助手应用时加入 ask_assistant 共十二个，严格参数结构，整次运行字节相同。</dd>'),
    filled);
    assert.doesNotMatch(filled, /query_world|memory_recent|memory_time_range|三个记忆查询|共十个/);
  } finally { app.close(); }
});

/** @brief 不读录制夹具，按七层合同内联构造一个现行行动请求：角色原文取自提示的唯一来源 LIFE_SYSTEM_LAYER，工具层是
 * 提示里的紧凑分组（出行与在地点做事的行带 detail，睡眠没有），工具数组含两个开始工具。 */
function inlineContextRequest() {
  const prompt = readFileSync(path.join(__dirname, '../../../src/worldmock/agents/prompt/life_prompt.py'), 'utf8');
  const role = /LIFE_SYSTEM_LAYER[^=]*= \{\s*"layer": "系统层",\s*"role": "([^"]+)"/.exec(prompt)[1];
  const toolLayer = {layer: '工具层', groups: [
    {kind: 'location', action: 'travel', shared: {state: '全天营业', available: true}, targets: [
      {name: '公司', detail: '步行', price: '0 元', duration: '约 32 分钟', note: '费力'},
      {name: '公司', detail: '公共交通', price: '2 元', duration: '约 8 分钟', note: '轻松'}]},
    {kind: 'location', action: 'interact', shared: {state: '全天营业', available: true}, targets: [
      {name: '家', detail: '测试休息', duration: '约 15 分钟'}]},
    {kind: 'location', action: 'sleep', shared: {state: '全天营业', available: true, note: '现在不欠觉'},
      targets: [{name: '家'}]},
  ], callable_index: {}};
  const layers = ['人设层', '记忆层', '待办层', '工具层', '环境层', '进度层'].map(
    layer => (layer === toolLayer.layer ? toolLayer : {layer}));
  return {model: 'test-model', messages: [
    {role: 'system', content: JSON.stringify({layer: '系统层', role, rules: []})},
    {role: 'user', content: JSON.stringify(layers)}],
  tools: ['start_main_activity', 'start_side_activity'].map(name => ({type: 'function', function: {name}}))};
}

test('context drills into an inline current tool layer and lists travel methods and location units by detail', async () => {
  const app = await viewer([contextEvent('current', inlineContextRequest())]);
  try {
    assert.deepEqual(Array.from(app.run('ContextView.index()'), item => item.stage), ['action']);
    await app.context();
    await app.get('button:message:1:tool').onclick();
    const select = app.get('#ctx-item');
    const labels = Array.from(select.innerHTML.matchAll(/<option[^>]*>([^<]*)<\/option>/g), match => match[1]);
    assert.deepEqual(labels, ['整层原文',
      '公司（location）', '公司 · 出行 · 步行 · 可用',
      '公司（location）', '公司 · 出行 · 公共交通 · 可用',
      '家（location）', '家 · 做 · 测试休息 · 可用',
      '家（location）', '家 · 睡觉 · 可用']);
    // 选中「公司 · 出行 · 公共交通」一项：正文是这一行的完整字段，动作在前，保持原始 JSON。
    select.value = '3';
    select.onchange();
    assert.deepEqual(JSON.parse(app.get('#ctx-raw').textContent), {action: 'travel', state: '全天营业', available: true,
      name: '公司', detail: '公共交通', price: '2 元', duration: '约 8 分钟', note: '轻松', kind: 'location'});
    // 工具定义块的「填入」说明是现行工具面的定稿，不读录制样例：含 continue_activity 与 lookup_targets，共十一个。
    await app.get('button:tools').onclick();
    const filled = app.get('#ctx-body').innerHTML;
    assert.ok(filled.includes('<dt>填入</dt><dd>未配置个人助手应用时含八个世界请求工具（两个开始工具、continue_activity、search_world、' +
      '三个活动控制工具与计划修订）、lookup_targets、recall_task_summary 与 search_memory 共十一个；' +
      '配置个人助手应用时加入 ask_assistant 共十二个，严格参数结构，整次运行字节相同。</dd>'),
    filled);
    assert.doesNotMatch(filled, /query_world|世界查询|三个记忆查询|共十个/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('context index respects the actual first message role and tools field type', async () => {
  const wrongRole = contextRequest();
  wrongRole.messages[0].role = 'user';
  const nullTools = contextRequest();
  nullTools.tools = null;
  const app = await viewer([contextEvent('wrong-role', wrongRole),contextEvent('null-tools',nullTools)]);
  try {
    assert.deepEqual(Array.from(app.run('ContextView.index()'), item => item.stage), ['other','other']);
    assert.equal((await app.run('ContextView.read(2)')).current.stage, 'other');
  } finally { app.close(); }
});

test('context comparison keeps the slicing note when only the previous input was sliced into layers', async () => {
  const current = contextRequest();
  current.messages[1].content = current.messages[1].content.replace('"layer":"记忆层"', '"layer":"记忆"');
  const app = await viewer([contextEvent('before',contextRequest()),contextEvent('after',current)]);
  try {
    await app.run('ContextView.select(2)');
    await app.get('#ctx-view').onchange({target:{value:'comparison'}});
    const html = app.get('#ctx-body').innerHTML;
    assert.ok(html.includes('退出当前输入'));
    assert.ok(html.includes('按顶层数组无损切片'));
    assert.ok(html.includes('未解析'));
  } finally { app.close(); }
});

test('action request summaries show self_note as unverified only when the reply had text', async t => {
  const view = await viewer([
    event('action_requested', {tool_name: 'start_side_activity',
      request: {action: 'interact', target: ['哔哩哔哩'], prefer: null},
      request_sha256: 'f'.repeat(64), reused: false, self_note: '先歇一会儿，再去买菜。'}),
    event('action_requested', {tool_name: 'start_main_activity', request: {action: 'sleep', target: '450', detail: null},
      request_sha256: 'e'.repeat(64), reused: false, self_note: null}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '请求 开始副槽位活动 · 使用 · 哔哩哔哩 · self_note（未经核验）：先歇一会儿，再去买菜。');
  assert.equal(view.summary(2), '请求 开始主槽位活动 · 睡觉 · 450 分钟');
  assert.deepEqual(view.errors, []);
});

/** @brief 构造受理或进展活动，目标名称由测试指定。 */
function activity(type, id, fields, extra = {}) {
  return event(type, {activity: {
    activity_id: id, status: 'active', planned_duration_seconds: 600,
    started_at: epoch, elapsed_seconds: 60, ...fields,
  }}, {activity_id: id, ...extra});
}

/** @brief 构造 start_main_activity 请求：action、target、detail 三个键都出现，睡眠的 detail 为 null。 */
function mainRequest(action, target, detail = null) {
  return event('action_requested', {tool_name: 'start_main_activity', request: {action, target, detail}});
}

/** @brief 构造 start_side_activity 请求：三个键都出现，target 恒为名称数组（购买一份写一项），prefer 缺省为 null。 */
function sideRequest(action, target, prefer = null) {
  return event('action_requested', {tool_name: 'start_side_activity', request: {action, target, prefer}});
}

/** @brief 只换掉用例文件目录里某几组行的目录（其余组照用例文件）。 */
function catalogWith(tables) {
  return {...CASES.catalog, ...tables};
}

test('locations accumulate across people and replace fixed home office market labels', async t => {
  const locations = [
    {location_id: 'poi-3538660453', name: '菜饭骨头汤'},
    {location_id: 'home', name: '张江公寓'},
    {location_id: 'office', name: '人工智能研发中心'},
    {location_id: 'market', name: '浦东便民市场'},
  ];
  // 两个人物去过的地点都按同一份冻结目录取名；最后一处是第二个人物去的。
  const events = locations.flatMap((place, index) => {
    const person = {agent_id: index === locations.length - 1 ? 2 : 1};
    return [{...mainRequest('travel', place.name, '步行'), ...person},
      activity('action_accepted', `go-${place.location_id}`, {kind: 'travel', destination_id: place.location_id},
        person),
      activity('activity_progress', `go-${place.location_id}`, {kind: 'travel', destination_id: place.location_id},
        person)];
  });
  const view = await viewer(events, {catalog: catalogWith({locations})});
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), locations.map(place => `→ ${place.name}`));
  locations.forEach((place, index) => {
    for (const offset of [1, 2, 3]) assert.ok(view.summary(index * 3 + offset).includes(place.name));
    assert.equal(view.summary(index * 3 + 1), `请求 开始主槽位活动 · ${place.name} · 出行 · 步行`);
  });
  assert.deepEqual(view.errors, []);
});

test('graph travel shows recorded origin destination and every path place', async t => {
  const names = ['张江公寓', '社区便利店', '人工智能研发中心'];
  const ids = ['home', 'shop', 'office'];
  const data = {trip_id:'home->office:walking', origin_id:'home', destination_id:'office',
    path:ids, distance_meters:3274};
  const view = await viewer([
    activity('action_accepted', 'commute', {kind:'travel', location_id:'home', destination_id:'office',
      travel_method_id:'walking', data}),
    activity('activity_progress', 'commute', {kind:'travel', location_id:'home', destination_id:'office',
      travel_method_id:'walking', data}),
  ], {catalog: catalogWith({locations: ids.map((location_id, index) => ({location_id, name: names[index]}))})});
  t.after(() => view.close());
  // 自带的步行不在目录里，名称固定；出行行在路线前写出行方式名称
  const route = '步行 · 张江公寓 → 人工智能研发中心 · 路径：张江公寓 → 社区便利店 → 人工智能研发中心';
  assert.deepEqual(targets(view.activities()), [route]);
  for (const sequence of [1, 2]) {
    assert.ok(view.summary(sequence).includes(route));
    assert.doesNotMatch(view.summary(sequence), /home|shop|office|3274|walking/);
  }
  assert.deepEqual(view.errors, []);
});

test('travel shows the dataset name of its travel method from the recorded catalog bindings', async t => {
  const trip = travel_method_id => ({kind: 'travel', destination_id: 'office', travel_method_id,
    data: {action: 'travel'}});
  const view = await viewer([
    activity('action_accepted', 'by-bus', trip('bus')),
    activity('action_accepted', 'by-ferry', trip('ferry-line-2')),
    activity('action_accepted', 'on-foot', trip('walking')),
    activity('action_accepted', 'unrecorded', trip('hovercraft')),
  ], {catalog: withCatalog({travel_methods: [{travel_method_id: 'ferry-line-2', name: '二号线轮渡'}]})});
  t.after(() => view.close());
  // 名称取本次运行冻结的出行方式目录；没有登记的身份显式报告缺失，不猜测也不显示引擎自带的旧说法
  assert.deepEqual(targets(view.activities()), [
    '公共交通 · → 公司', '二号线轮渡 · → 公司', '步行 · → 公司', '名称缺失（hovercraft） · → 公司']);
  assert.equal(view.summary(1), '已受理 · 出行 · 公共交通 · → 公司 · 计划 10分');
  assert.doesNotMatch(view.activities(), /乘公交车|乘出租车|ferry-line-2|"bus"/);
  assert.deepEqual(view.errors, ['Missing recorded object name: hovercraft']);
});

test('app pushes preserve registered names and complete source facts', async t => {
  const view = await viewer([event('environment_event', {kind:'app_push', push_id:'push-one',
    app_id:'app-douyin', app:'抖音', content_id:'video-one', title:'城市生活短视频',
    summary:'下班路上的城市见闻。', issued_at:epoch}, {visibility:'agent'})]);
  t.after(() => view.close());
  assert.ok(view.summary(1).includes('抖音 · 《城市生活短视频》'));
  assert.ok(view.summary(1).includes('下班路上的城市见闻。'));
  assert.doesNotMatch(view.summary(1), /app-douyin|video-one|push-one|undefined/);
  assert.deepEqual(view.errors, []);
});

test('goods receipt and alarm events use the current environment labels', async t => {
  const view = await viewer([
    event('environment_event', {kind: 'goods_received', order_id: 'order-one', goods_id: 'goods-milk',
      category: 'drink', quantity: 1, provided: 100, applied: 100}),
    event('environment_event', {kind: 'callback_reminder', rule_id: 'state-reminder'}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '世界事件 · 商品收货');
  assert.equal(view.summary(2), '世界事件 · 状态提醒');
  assert.deepEqual(view.errors, []);
});

test('phone records written by the engine use their own environment labels', async t => {
  const view = await viewer([
    event('environment_event', {kind: 'app_foreground', app_id: 'amap', step: 'navigation',
      interval_start: epoch, interval_end: epoch + 660}, {visibility: 'system'}),
    event('environment_event', {kind: 'order_notification', app_id: 'luckin', order_ids: ['order-one'],
      title: '订单已发货', summary: '冰美式已发货'}, {visibility: 'system'}),
    event('environment_event', {kind: 'location_entered', session_id: 'session-1-0003', location_id: 'office',
      entry_kind: 'arrival'}, {visibility: 'system'}),
    event('environment_event', {kind: 'location_left', session_id: 'session-1-0001', location_id: 'home'},
      {visibility: 'system'}),
  ], {catalog: withCatalog({apps: [{app_id: 'luckin', name: '瑞幸咖啡'}]})});
  t.after(() => view.close());
  assert.equal(view.summary(1), '世界事件 · app 前台 · 高德地图 · 导航');
  assert.equal(view.summary(2), '世界事件 · 订单通知 · 瑞幸咖啡 · 订单已发货');
  assert.equal(view.summary(3), '世界事件 · 进入地点');
  assert.equal(view.summary(4), '世界事件 · 离开地点');
  assert.deepEqual(view.errors, []);
});

test('each activity shows its actual current episode title without mixing another activity', async t => {
  const episodes = withCatalog({apps: [{app_id: 'app-bili', name: '哔哩哔哩'}], contents: [
    {content_id: 'episode-one', title: '春日剧集第一集', series: {episode: 1, title: '春日剧集'}},
    {content_id: 'episode-two', title: '春日剧集第二集', series: {episode: 2, title: '春日剧集'}},
    {content_id: 'walk-talk', title: '城市散步'}]});
  const watch = content_id => ({kind: 'interact', location_id: 'home', content_title: '旧快照里的标题',
    data: {action: 'interact', app_id: 'app-bili', content_id}});
  const view = await viewer([
    activity('action_accepted', 'watch-first', watch('episode-one')),
    activity('activity_progress', 'watch-first', watch('episode-two')),
    activity('activity_progress', 'watch-first', watch('episode-two')),
    activity('action_accepted', 'watch-second', {kind: 'interact', location_id: 'home', content_title: '旧快照里的标题',
      data: {action: 'interact', app_id: null, content_id: 'walk-talk'}}, {agent_id: 2}),
    activity('activity_progress', 'watch-first', watch('episode-two')),
  ], {catalog: episodes});
  t.after(() => view.close());
  // 活动表按活动列全各条事件指向的内容；app 里的系列只列各集标题，不写系列名；在地点做的事写「在<地点>：<单元名>」。
  assert.deepEqual(targets(view.activities()), ['使用哔哩哔哩《春日剧集第一集》《春日剧集第二集》', '在家：城市散步']);
  assert.equal(view.summary(1), '已受理 · 使用哔哩哔哩《春日剧集第一集》 · 计划 10分');
  assert.equal(view.summary(2), '活动段 · 使用哔哩哔哩《春日剧集第二集》 · 进行中 · 已进行 1分');
  assert.equal(view.summary(4), '已受理 · 在家：城市散步 · 计划 10分');
  // 标题只按内容身份取冻结目录，快照随带的 content_title 不读。
  assert.doesNotMatch(view.activities() + view.state.events.map(entry => entry.sum).join(''), /旧快照里的标题/);
  assert.deepEqual(view.errors, []);
});

test('progress-only activity titles name both activity rows and request summaries', async t => {
  const title = '城市生活随笔';
  const view = await viewer([
    mainRequest('interact', '家', title),
    activity('activity_progress', 'only-progress', {kind: 'interact', location_id: 'home',
      data: {action: 'interact', app_id: null, content_id: 'article'}}),
  ], {catalog: withCatalog({contents: [{content_id: 'article', title}]})});
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), [`在家：${title}`]);
  assert.equal(view.summary(1), `请求 开始主槽位活动 · 家 · 做 · ${title}`);
  assert.equal(view.summary(2), `活动段 · 在家：${title} · 进行中 · 已进行 1分`);
  assert.deepEqual(view.errors, []);
});

test('the two start tools display their own arguments: place, action and detail, or action and the named objects', async t => {
  const view = await viewer([
    sideRequest('purchase', ['菜饭', '菜饭', '柠檬茶']),
    sideRequest('interact', ['哔哩哔哩']),
    mainRequest('travel', '张江公寓', '驾车'),
    mainRequest('interact', '张江公寓', '测试休息'),
    mainRequest('sleep', '450'),
  ]);
  t.after(() => view.close());
  // 副工具：动作在前，名称数组照所写顺序以顿号相连，同名写两次就是两份；用内容 app 的动作写「使用」。
  assert.equal(view.summary(1), '请求 开始副槽位活动 · 购买 · 菜饭、菜饭、柠檬茶');
  assert.equal(view.summary(2), '请求 开始副槽位活动 · 使用 · 哔哩哔哩');
  // 主工具：地点名、动作、detail（出行方式名称或内容单元名）；在地点做事写「做」；睡眠只写分钟数。
  assert.equal(view.summary(3), '请求 开始主槽位活动 · 张江公寓 · 出行 · 驾车');
  assert.equal(view.summary(4), '请求 开始主槽位活动 · 张江公寓 · 做 · 测试休息');
  assert.equal(view.summary(5), '请求 开始主槽位活动 · 睡觉 · 450 分钟');
  for (const sequence of [1, 2, 3, 4, 5]) {
    assert.doesNotMatch(view.summary(sequence),
      /food-rice|purchase|interact|travel|sleep|start_main_activity|start_side_activity|null|undefined|进行/);
  }
  assert.deepEqual(view.errors, []);
});

test('readableReq reads the two start tools directly and keeps no branch for the deleted start_activity', async t => {
  const view = await viewer([
    event('action_requested', {tool_name: 'start_activity',
      request: {items: [{action: 'walk', target: '公司'}, {action: 'interact', target: '美团'}]}}),
  ]);
  t.after(() => view.close());
  const readable = (tool, request) => view.run(`readableReq(${JSON.stringify(tool)}, ${JSON.stringify(request)})`);
  assert.equal(view.run('TOOL_LABELS.start_main_activity'), '开始主槽位活动');
  assert.equal(view.run('TOOL_LABELS.start_side_activity'), '开始副槽位活动');
  for (const [detail, text] of [['步行', '公司 · 出行 · 步行'], ['驾车', '公司 · 出行 · 驾车'],
    ['打车', '公司 · 出行 · 打车'], ['公共交通', '公司 · 出行 · 公共交通']]) {
    assert.equal(readable('start_main_activity', {action: 'travel', target: '公司', detail}), text);
  }
  // 动作名取「上下文」画面的同一张中文表：槽位 1 的开始工具按地点取词写「做」，槽位 2 的按 app 取词写「使用」。
  assert.equal(readable('start_main_activity', {action: 'interact', target: '家', detail: '测试闲聊'}),
    '家 · 做 · 测试闲聊');
  assert.equal(readable('start_main_activity', {action: 'sleep', target: '10', detail: null}), '睡觉 · 10 分钟');
  // 请求在事件里既可能是对象也可能是 JSON 文本（时间线索引取出的原文），两种读法结果相同。
  assert.equal(readable('start_main_activity', JSON.stringify({action: 'sleep', target: '720', detail: null})),
    '睡觉 · 720 分钟');
  assert.equal(readable('start_side_activity', {action: 'purchase', target: ['牛肉面']}), '购买 · 牛肉面');
  assert.equal(readable('start_side_activity', {action: 'purchase', target: ['牛肉面', '薯片', '薯片']}),
    '购买 · 牛肉面、薯片、薯片');
  assert.equal(readable('start_side_activity', {action: 'interact', target: ['哔哩哔哩']}), '使用 · 哔哩哔哩');
  // 已删除的工具没有标签也没有读取分支：工具名原样显示，请求内容不被解读成两个开始工具的任何一种。
  assert.equal(view.run('TOOL_LABELS.start_activity'), undefined);
  assert.equal(readable('start_activity', {items: [{action: 'walk', target: '公司'}]}), '');
  assert.equal(view.summary(1), '请求 start_activity · ');
  assert.deepEqual(view.errors, []);
});

test('start and search_world requests show prefer and the search action', async t => {
  const view = await viewer([
    sideRequest('purchase', ['冰美式咖啡'], '瑞幸咖啡'),
    sideRequest('purchase', ['牛肉面']),
    event('action_requested', {tool_name: 'search_world', request: {query: '食品', prefer: '美团外卖'}}),
    event('action_requested', {tool_name: 'search_world', request: {query: '纸巾、零食', prefer: null}}),
    sideRequest('interact', ['哔哩哔哩']),
    event('action_requested', {tool_name: 'query_world', request: {action: 'search', category: 'meal', offset: 0}}),
  ]);
  t.after(() => view.close());
  // prefer 不为 null 时在名称后写「 · 想用 <人物所写的原文>」（样例环境登记的是「美团」，写「美团外卖」也照原文），null 时不写。
  assert.equal(view.summary(1), '请求 开始副槽位活动 · 购买 · 冰美式咖啡 · 想用 瑞幸咖啡');
  assert.equal(view.summary(2), '请求 开始副槽位活动 · 购买 · 牛肉面');
  // 搜索的动作名取「上下文」画面的同一张中文表。
  assert.equal(view.summary(3), '请求 搜索世界 · 搜索 · 食品 · 想用 美团外卖');
  assert.equal(view.summary(4), '请求 搜索世界 · 搜索 · 纸巾、零食');
  assert.equal(view.summary(5), '请求 开始副槽位活动 · 使用 · 哔哩哔哩');
  assert.equal(view.run("ViewerContext.actionWord('search', 'app')"), '搜索');
  assert.equal(view.run('TOOL_LABELS.search_world'), '搜索世界');
  // 已删除的 query_world 没有中文名也没有请求摘要分支：工具名原样显示，请求内容不被解读。
  assert.equal(view.run('TOOL_LABELS.query_world'), undefined);
  assert.equal(view.run("readableReq('query_world', {action: 'search', category: 'meal', offset: 0})"), '');
  assert.equal(view.summary(6), '请求 query_world · ');
  for (const sequence of [1, 2, 3, 4, 5]) assert.doesNotMatch(view.summary(sequence), /null|undefined|query|prefer/);
  assert.deepEqual(view.errors, []);
});

test('plan_day is no longer a person tool while day plan revisions keep their label', async t => {
  const view = await viewer([
    event('action_requested', {tool_name: 'plan_day', request: {goals: [{goal: '上班'}]}}),
    event('action_requested', {tool_name: 'revise_day_plan', request: {goals: [{goal: '上班'}, {goal: '买菜'}]}}),
  ]);
  t.after(() => view.close());
  assert.equal(view.run("TOOL_LABELS.plan_day"), undefined);
  assert.equal(view.summary(1), '请求 plan_day · ');
  assert.doesNotMatch(view.summary(1), /当日目标|项目标/);
  assert.equal(view.summary(2), '请求 调整当日目标 · 2 项目标');
});

test('day session tools, compaction event and overview cache metrics render clearly', async t => {
  const view = await viewer([
    event('action_requested', {tool_name: 'continue_activity', request: {summary: '继续专心整理周报。'}}),
    event('action_requested', {tool_name: 'lookup_targets', request: {kind: 'location', query: '咖啡', page: 2}}),
    event('environment_event', {kind: 'day_session_compacted', compaction_count: 1}),
    event('model_response', {phase: 'response', response: {model: 'm', usage: {
      prompt_tokens: 200, completion_tokens: 20, total_tokens: 220,
      prompt_tokens_details: {cached_tokens: 150}}}}),
  ]);
  t.after(() => view.close());
  assert.equal(view.run('TOOL_LABELS.continue_activity'), '继续当前活动');
  assert.equal(view.run('TOOL_LABELS.lookup_targets'), '检索目标');
  assert.equal(view.run('ENVK_LABELS.day_session_compacted'), '日内上下文压缩');
  assert.equal(view.summary(1), '请求 继续当前活动 · 继续专心整理周报。');
  assert.equal(view.summary(2), '请求 检索目标 · location · 咖啡 · 第 2 页');
  assert.equal(view.summary(3), '世界事件 · 日内上下文压缩');
  const overview = view.overview();
  assert.ok(overview.includes('<span class="k">缓存命中令牌</span><span class="v">150</span>'));
  assert.ok(overview.includes('<span class="k">未命中令牌</span><span class="v">50</span>'));
  assert.ok(overview.includes('<span class="k">缓存命中率</span><span class="v">75.0%</span>'));
});

test('registered app names and content titles are read from the frozen catalog', async t => {
  const view = await viewer([
    activity('action_accepted','content',{kind:'interact',location_id:'home',content_title:'城市生活随笔',
      data:{action:'interact',app_id:'bilibili',content_id:'c-article'}}),
  ]);
  t.after(() => view.close());
  // 标题只按内容身份取冻结目录，快照随带的 content_title 不读。
  assert.deepEqual(targets(view.activities()), ['使用哔哩哔哩《测试文章》']);
  assert.equal(view.summary(1), '已受理 · 使用哔哩哔哩《测试文章》 · 计划 10分');
  assert.doesNotMatch(view.activities(), /城市生活随笔/);
  assert.deepEqual(view.errors, []);
});

test('session requests display each task with its own progress sentence', async t => {
  const memory = text => ({type: 'routine', text});
  const opinion = (about, text) => ({type: 'relationship', about, text});
  const item = (activity_name, summary, extra = {}) => ({activity_name, summary, ...extra});
  const view = await viewer([
    event('action_requested', {tool_name: 'report_status', request: {
      items: [item('整理访谈','完成提纲'),item('准备周会','列出议题')], errands: [],
    }}),
    event('action_requested', {tool_name: 'conclude_activity', request: {
      items: [item('整理访谈','已经提交纪要',{memories:[memory('纪要要当天交'),memory('先列提纲')],views:[]})], errands: [],
    }}),
    event('action_requested', {tool_name: 'conclude_activity', request: {
      items: [item('准备周会','议题定了',{memories:[],views:[]}),item('午饭','吃完了',{memories:[memory('菜饭偏咸')],views:[]})],
      errands: [],
    }}),
    event('action_requested', {tool_name: 'pause_activity', request: {
      items: [item('准备周会','先放一放')], errands: [],
    }}),
    event('action_requested', {tool_name: 'conclude_activity', request: {
      items: [item('午饭','吃完了',{memories:[],views:[]})], errands: [],
    }}),
    event('action_requested', {tool_name: 'report_status', request: {items: [
      item('整理访谈', '完成提纲'), item('准备周会', '列出议题'),
    ], errands: []}}),
    event('action_requested', {tool_name: 'conclude_activity', request: {items: [
      item('整理访谈', '已经提交纪要', {memories: [memory('纪要要当天交')], views: [opinion('王磊', '王磊很靠谱')]}),
      item('午饭', '吃完了', {memories: [], views: []}),
    ], errands: []}}),
    event('action_requested', {tool_name: 'pause_activity', request: {items: [item('准备周会', '先放一放')], errands: []}}),
    event('action_requested', {tool_name: 'conclude_activity', request: {items: [
      item('准备周会', '议题定了', {memories: [], views: []}),
    ], errands: []}}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '请求 播报进展 · 整理访谈：完成提纲；准备周会：列出议题');
  assert.equal(view.summary(2), '请求 结束活动 · 整理访谈：已经提交纪要 · 记忆 2 条');
  assert.equal(view.summary(3), '请求 结束活动 · 准备周会：议题定了；午饭：吃完了 · 记忆 1 条');
  assert.equal(view.summary(4), '请求 暂停活动 · 准备周会：先放一放');
  assert.equal(view.summary(5), '请求 结束活动 · 午饭：吃完了 · 记忆 0 条');
  assert.ok(!view.summary(1).includes('task='));
  // 现行一项一个对象的请求经 controlItems 读出同样的逐项配对，看法与普通记忆合计计数（第六章「一项一个对象」）。
  assert.equal(view.summary(6), view.summary(1));
  assert.equal(view.summary(7), '请求 结束活动 · 整理访谈：已经提交纪要；午饭：吃完了 · 记忆 2 条');
  assert.equal(view.summary(8), view.summary(4));
  assert.equal(view.summary(9), '请求 结束活动 · 准备周会：议题定了 · 记忆 0 条');
  const read = request => JSON.parse(JSON.stringify(view.run(`controlItems('conclude_activity', ${
    JSON.stringify(request)}).map(entry => [entry.name, entry.summary, entry.memories.map(one => one.text)])`)));
  assert.deepEqual(read({items: [
    item('整理访谈', '已经提交纪要', {memories: [memory('纪要要当天交')], views: [opinion('王磊', '王磊很靠谱')]}),
  ], errands: []}), [['整理访谈','已经提交纪要',['纪要要当天交','王磊很靠谱']]]);
  assert.throws(() => read({task:['整理访谈'],summary:['完成']}), /requires items/);
  // 带 items 而缺请求级 errands 的控制请求是旧形状记录，镜像实现同 control_items 一样报错（个人事务规格 2.9）。
  assert.throws(() => read({items: [item('整理访谈', '已经提交纪要', {memories: [], views: []})]}), /requires errands/);
  assert.throws(() => read({items: [item('整理访谈', '已经提交纪要', {memories: [], views: []})], errands: null}),
    /requires errands/);
  assert.deepEqual(view.errors, []);
  for (const entry of view.state.events) assert.doesNotMatch(entry.sum, /undefined/);
});

test('activity end reasons name reminders route and partner endings pauses and cancellations', async t => {
  const reasons = [
    ['route_ended', '随出行结束'], ['feedback', '反馈中断'],
    ['paused', '已暂停'], ['cancelled', '主动结束'], ['planned_end', '按计划结束'],
  ];
  const rest = {kind: 'interact', location_id: 'home', data: {action: 'interact', app_id: null, content_id: 'c-rest'}};
  const view = await viewer([
    ...reasons.map(([boundary_type], index) => activity('activity_progress', `ended-${index}`, {
      ...rest, status: 'completed', boundary_type,
    })),
    activity('activity_progress', 'truncated', {...rest, status: 'truncated', boundary_type: 'experiment_end'}),
  ]);
  t.after(() => view.close());
  reasons.forEach(([, label], index) => assert.ok(view.summary(index + 1).endsWith(` · ${label}`)));
  assert.ok(view.summary(reasons.length + 1).endsWith(' · 运行截止'));
  for (const item of view.state.events) assert.doesNotMatch(item.sum, /undefined/);
});

test('environment events name midnight plans and activity lifecycle records', async t => {
  const remindAt = Date.parse('2026-01-05T08:00:00+08:00') / 1000;
  const lifecycle = [
    ['activity_concluded', '活动收尾'], ['activity_paused', '活动暂停'],
    ['activity_resumed', '活动恢复'], ['activity_truncated', '活动截断'],
  ];
  const view = await viewer([
    event('environment_event', {kind: 'day_plan_generated', day_plan: {day_end: epoch + 86400, goals: [
      {intent_kind: '工作', goal: '按时上班', registered_at: epoch, remind_at: remindAt},
      {intent_kind: '生活', goal: '买菜', registered_at: epoch, remind_at: null},
    ]}}, {visibility: 'system'}),
    event('environment_event', {kind: 'day_plan_generated', day_plan: {day_end: epoch + 86400, goals: []}}),
    ...lifecycle.map(([kind]) => event('environment_event', {kind, activity_id: 'act-1', activity: {
      activity_id: 'act-1', kind: 'interact', name: '等待（1月5日 06:00 起）',
    }})),
    event('environment_event', {kind: 'body_settlement'}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '世界事件 · 零点计划生成 · 2 项目标 · 提醒 01/05 08:00');
  assert.equal(view.summary(2), '世界事件 · 零点计划生成 · 0 项目标');
  lifecycle.forEach(([, label], index) => assert.equal(
    view.summary(index + 3), `世界事件 · ${label} · 等待（1月5日 06:00 起）`));
  assert.equal(view.summary(lifecycle.length + 3), '世界事件 · body_settlement');
});

test('rejections show error code and reason without same-moment rounds', async t => {
  const view = await viewer([
    event('action_rejected', {error_code: 'ACTION_REQUEST_INVALID', reason: '所选的对象不在本轮列出的范围内'}),
    event('action_rejected', {error_code: 'ACTIVITY_DURATION_INVALID'}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '被拒绝 · ACTION_REQUEST_INVALID · 所选的对象不在本轮列出的范围内');
  assert.equal(view.summary(2), '被拒绝 · ACTIVITY_DURATION_INVALID');
  for (const sequence of [1, 2]) assert.doesNotMatch(view.summary(sequence), /同刻|连续拒绝/);
});

/** @brief 事务商品纯牛奶登记在冻结的商品目录里（在用例文件的目录行之外）。 */
const MILK_CATALOG = withCatalog({goods: [{goods_id: 'food-milk', name: '纯牛奶'}]});

test('decision starts show world state version and wake reasons from the frozen vocabulary', async t => {
  const names = ['planned_end','felt_band_change','delivery_arrival','reconsideration_interval',
    'rejection_feedback','session_open','progress_report_due','no_active_activity','reminder_due','duty_boundary','app_push'];
  const due = epoch + 3600;
  const view = await viewer([
    event('decision_started', {wakeup_id: 'w-1', world_state_version: 1, wake_reasons: ['session_open']}),
    event('decision_started', {wakeup_id: 'w-2', world_state_version: 2, wake_reasons: [
      'no_active_activity', 'reminder_due', 'progress_report_due']}),
    event('decision_started', {wakeup_id: 'w-3', world_state_version: 3, wake_reasons: []}),
    event('decision_started', {wakeup_id: 'w-4'}),
    // 词表含 reminder_due：同一人物同一时刻先交付一条事务提醒，该原因才有事务名称可写。
    errandEvent('errand_reminded', errandSnapshot({reminded_at: due}), {}, {occurred_at: due}),
    event('decision_started', {wakeup_id: 'w-5', world_state_version: 4, wake_reasons: names}, {occurred_at: due}),
  ], {catalog: MILK_CATALOG});
  t.after(() => view.close());
  const labelsByName = JSON.parse(view.run('JSON.stringify(WAKE_LABELS)'));
  assert.deepEqual(Object.keys(labelsByName).sort(), [...names].sort());
  assert.equal(labelsByName.app_push, 'app 推送');
  assert.equal(view.summary(1), '唤醒开始 · v1 · 唤醒：会话开始');
  assert.equal(view.summary(2), '唤醒开始 · v2 · 唤醒：没有进行中的活动、提醒到点、该播报进展');
  assert.equal(view.summary(3), '唤醒开始 · v3');
  assert.equal(view.summary(4), '唤醒开始');
  const labels = view.summary(6).split(' · 唤醒：')[1].split('、');
  assert.equal(labels.length, names.length);
  labels.forEach((label, index) => assert.match(label,
    names[index] === 'reminder_due' ? /^[一-鿿]+「买牛奶」$/ :
      names[index] === 'app_push' ? /^app 推送$/ : /^[一-鿿]+$/, names[index]));
  assert.deepEqual(view.errors, []);
});

/** @brief 控制请求里的一条个人事务变更：七个键全部写出（src/worldmock/state/interaction/requests.py 的 ErrandChange），fields 覆盖
 *  该变更种类要写的键。 */
function errandChange(change, name, fields = {}) {
  return {change, name, item: null, quantity: null, memo: null, remind_time: null, reason: null, ...fields};
}

/** @brief 事件载荷里的事务快照，按 ErrandState 的十二个字段（src/worldmock/state/planning/errands.py）；fields 覆盖个别字段。 */
function errandSnapshot(fields = {}) {
  return {errand_id: 'action-0007:errand:0', name: '买牛奶', product_id: 'food-milk', quantity: 2,
    progress: 0, memo: '下班顺路去便利店', registered_at: epoch, remind_at: epoch + 3600, reminded_at: null,
    origin_action_id: 'action-0007', origin_event_id: 'event-0042', ...fields};
}

/** @brief 一条个人事务事件的存储形状（src/worldmock/simulation_engine/scheduling/plans/errands.py 的 _draft）：environment_event，载荷为 {kind, errand}
 *  另加 extra（quantity_added 或 reason），决策、动作与活动身份为空，提醒与办成两种人物可见。 */
function errandEvent(kind, snapshot, extra = {}, envelope = {}) {
  return event('environment_event', {kind, errand: snapshot, ...extra}, {
    wakeup_id: null, action_id: null, activity_id: null, source_kind: 'environment',
    visibility: ['errand_completed', 'errand_reminded'].includes(kind) ? 'agent' : 'system', ...envelope,
  });
}

/** @brief 事务内部身份、来源动作与来源事件身份的形态：活动表、时间线与请求摘要里都不得出现。 */
const ERRAND_IDENTITY = /action-00\d\d|errand:\d|event-0042/;

test('control request summaries write each errand change kind and name after the activity summaries', async t => {
  const item = (activity_name, summary, extra = {}) => ({activity_name, summary, ...extra});
  const added = errandChange('新增', '买牛奶', {item: '纯牛奶', quantity: 2,
    memo: '下班顺路去便利店', remind_time: '18:30'});
  const updated = errandChange('更新', '取快递', {memo: '改到明早去驿站', remind_time: '08:00'});
  const cancelled = errandChange('取消', '订<蛋糕>', {reason: '聚会改期了'});
  const view = await viewer([
    event('action_requested', {tool_name: 'report_status', request: {
      items: [item('整理访谈', '完成提纲'), item('准备周会', '列出议题')], errands: [added]}}),
    event('action_requested', {tool_name: 'pause_activity', request: {
      items: [item('准备周会', '先放一放')], errands: [updated, cancelled]}}),
    event('action_requested', {tool_name: 'conclude_activity', request: {
      items: [item('午饭', '吃完了', {memories: [{type: 'routine', text: '菜饭偏咸'}], views: []})],
      errands: [cancelled, updated, added]}, self_note: '吃完顺手把牛奶记上。'}),
    event('action_requested', {tool_name: 'report_status', request: {items: [item('整理访谈', '完成提纲')], errands: []}}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '请求 播报进展 · 整理访谈：完成提纲；准备周会：列出议题 · 事务：新增「买牛奶」');
  assert.equal(view.summary(2), '请求 暂停活动 · 准备周会：先放一放 · 事务：更新「取快递」、取消「订<蛋糕>」');
  assert.equal(view.summary(3), '请求 结束活动 · 午饭：吃完了 · 记忆 1 条 · 事务：取消「订<蛋糕>」、更新「取快递」、新增「买牛奶」' +
    ' · self_note（未经核验）：吃完顺手把牛奶记上。');
  assert.equal(view.summary(4), '请求 播报进展 · 整理访谈：完成提纲');
  const row = view.run('tlRow(S.events[1]).innerHTML');
  assert.ok(row.includes('更新「取快递」、取消「订&lt;蛋糕&gt;」') && !row.includes('<蛋糕>'));
  assert.deepEqual(view.errors, []);
  for (const entry of view.state.events) assert.doesNotMatch(entry.sum, /undefined|null/);
});

test('errand changes are read by the same rule as control_errands: seven keys present, values as written', async t => {
  const view = await viewer([]);
  t.after(() => view.close());
  // 七个键与顺序取自 Python 读取入口的 _ERRAND_KEYS，镜像实现不得另立一套。
  const reader = readFileSync(path.join(__dirname, '../../../src/worldmock/state/interaction/control_items.py'), 'utf8');
  const keys = [.../_ERRAND_KEYS = \(([^)]*)\)/.exec(reader)[1].matchAll(/"([a-z_]+)"/g)].map(match => match[1]);
  assert.equal(keys.length, 7);
  assert.deepEqual(JSON.parse(JSON.stringify(view.run('ERRAND_CHANGE_KEYS'))), keys);
  const read = request => JSON.parse(JSON.stringify(view.run(`controlErrands(${JSON.stringify(request)})`)));
  const added = errandChange('新增', '买牛奶', {item: '纯牛奶', quantity: 2, remind_time: '18:30'});
  const cancelled = errandChange('取消', '订<蛋糕>', {reason: '聚会改期了'});
  assert.deepEqual(read({items: [], errands: [added, cancelled]}), [added, cancelled]);
  assert.deepEqual(read({items: [], errands: [{...added, extra: 1}]}).map(Object.keys), [keys]);
  assert.deepEqual(read({items: [], errands: []}), []);
  // 只查键在不在，不查值的类型：值照请求所写读出（请求模型在记录之前已校验类型）。
  assert.deepEqual(read({items: [], errands: [{...added, name: 5, quantity: '两份'}]}),
    [{...added, name: 5, quantity: '两份'}]);
  assert.throws(() => read({items: []}), /requires errands/);
  assert.throws(() => read({items: [], errands: {}}), /requires errands/);
  for (const entry of [null, '新增', 7, [added]]) {
    assert.throws(() => read({items: [], errands: [entry]}), /errand change is not an object/, JSON.stringify(entry));
  }
  for (const key of keys) {
    const {[key]: dropped, ...rest} = added;
    assert.throws(() => read({items: [], errands: [added, rest]}), new RegExp(`errand change lacks ${key}$`), key);
  }
  assert.throws(() => read({items: [], errands: [{change: '新增', name: '买牛奶'}]}), /errand change lacks item$/);
});

test('a control request that is not in the current shape fails the timeline index instead of being summarised', async () => {
  const item = (activity_name, summary, extra = {}) => ({activity_name, summary, ...extra});
  const requested = (tool_name, request) => [event('action_requested', {tool_name, request})];
  const closing = [item('午饭', '吃完了', {memories: [], views: []})];
  // 页面加载数据库走的就是加载入口这一步（handleFiles 把它的报错显示为加载失败）：缺 errands 的旧形状记录不留读取分支。
  for (const [tool, items] of [['report_status', [item('整理访谈', '完成提纲')]],
    ['pause_activity', [item('准备周会', '先放一放')]], ['conclude_activity', closing]]) {
    await assert.rejects(viewer(requested(tool, {items})), /Activity control request requires errands/, tool);
    await assert.rejects(viewer(requested(tool, {items, errands: null})), /requires errands/, tool);
    await assert.rejects(viewer(requested(tool, {items, errands: {}})), /requires errands/, tool);
    await assert.rejects(viewer(requested(tool, {errands: []})), /requires items/, tool);
    // 条目级的出入与缺键同等对待：一条变更不是对象或缺七键之一，整库不加载。
    await assert.rejects(viewer(requested(tool, {items, errands: [null]})), /errand change is not an object/, tool);
    await assert.rejects(viewer(requested(tool, {items, errands: [{change: '新增', name: '买牛奶'}]})),
      /errand change lacks item/, tool);
    const view = await viewer(requested(tool, {items, errands: [errandChange('取消', '买牛奶', {reason: '不买了'})]}));
    assert.ok(view.summary(1).endsWith(' · 事务：取消「买牛奶」'), view.summary(1));
    view.close();
  }
  // 其他工具的请求不带 errands，照常显示。
  const other = await viewer([sideRequest('interact', ['哔哩哔哩'])]);
  assert.equal(other.summary(1), '请求 开始副槽位活动 · 使用 · 哔哩哔哩');
  other.close();
});

test('errand events show their Chinese wording, the errand name and the recorded product, never the errand identity', async t => {
  const due = epoch + 3600;
  const kinds = [
    ['errand_registered', '事务记下', {}, {}],
    ['errand_updated', '事务更新', {memo: '改到晚饭后去', remind_at: due + 1800}, {}],
    ['errand_progressed', '事务进展', {progress: 1}, {quantity_added: 1}],
    ['errand_reminded', '事务提醒', {progress: 1, reminded_at: due}, {}],
    ['errand_completed', '事务办成', {progress: 2, reminded_at: due}, {quantity_added: 1}],
    ['errand_cancelled', '事务取消', {}, {reason: '聚会改期了'}],
  ];
  const view = await viewer([
    activity('action_accepted', 'act-wait', {kind: 'interact', location_id: 'home',
      data: {action: 'interact', app_id: null, content_id: 'c-rest'}}),
    ...kinds.map(([kind, , fields, extra]) => errandEvent(kind, errandSnapshot(fields), extra)),
  ], {catalog: MILK_CATALOG});
  t.after(() => view.close());
  for (const [index, [kind, label]] of kinds.entries()) {
    assert.equal(view.summary(index + 2), `世界事件 · ${label} · 「买牛奶」 · 商品 纯牛奶`, kind);
    assert.equal(JSON.parse(await view.run(`fetchBody(${index + 2})`)).data.errand.errand_id,
      'action-0007:errand:0', 'the stored event keeps its snapshot');
  }
  const hidden = new RegExp(`${ERRAND_IDENTITY.source}|food-milk`);
  view.state.events.forEach((entry, index) => {
    assert.doesNotMatch(entry.sum, hidden);
    assert.doesNotMatch(view.run(`tlRow(S.events[${index}]).innerHTML`), hidden);
  });
  assert.doesNotMatch(view.activities(), hidden);
  assert.deepEqual(view.errors, []);
});

test('an errand product without a recorded name is reported as missing and an errand is never named by its identity', async t => {
  const name = '<img src=x onerror=alert(1)>';
  const view = await viewer([
    errandEvent('errand_registered', errandSnapshot({name: '买早餐', product_id: 'food-unlisted'})),
    errandEvent('errand_completed', errandSnapshot({progress: 2}), {quantity_added: 2}),
    errandEvent('errand_registered', errandSnapshot({name: ' \t ', errand_id: 'action-0009:errand:1'})),
    errandEvent('errand_registered', errandSnapshot({name, errand_id: 'action-0010:errand:0'})),
    // 名称与事务内部身份相同（含两侧空白）不是有效名称：照缺失提示，身份不进时间线；没有名称键的快照同样缺失。
    errandEvent('errand_updated', errandSnapshot({name: 'action-0011:errand:0', errand_id: 'action-0011:errand:0'})),
    errandEvent('errand_cancelled', errandSnapshot({name: ' action-0012:errand:3 ', errand_id: 'action-0012:errand:3'}),
      {reason: '不办了'}),
    errandEvent('errand_registered', {errand_id: 'action-0013:errand:0', product_id: 'food-milk'}),
    errandEvent('errand_registered', errandSnapshot({name: 7, errand_id: 'action-0014:errand:0'})),
  ], {catalog: MILK_CATALOG});
  t.after(() => view.close());
  assert.equal(view.summary(1), '世界事件 · 事务记下 · 「买早餐」 · 商品 名称缺失（food-unlisted）');
  assert.equal(view.summary(2), '世界事件 · 事务办成 · 「买牛奶」 · 商品 纯牛奶');
  assert.equal(view.summary(3), '世界事件 · 事务记下 · 名称缺失（个人事务） · 商品 纯牛奶');
  assert.equal(view.summary(4), `世界事件 · 事务记下 · 「${name}」 · 商品 纯牛奶`);
  assert.equal(view.summary(5), '世界事件 · 事务更新 · 名称缺失（个人事务） · 商品 纯牛奶');
  assert.equal(view.summary(6), '世界事件 · 事务取消 · 名称缺失（个人事务） · 商品 纯牛奶');
  assert.equal(view.summary(7), '世界事件 · 事务记下 · 名称缺失（个人事务） · 商品 纯牛奶');
  assert.equal(view.summary(8), '世界事件 · 事务记下 · 名称缺失（个人事务） · 商品 纯牛奶');
  const row = view.run('tlRow(S.events[3]).innerHTML');
  assert.ok(row.includes('「&lt;img src=x onerror=alert(1)&gt;」') && !row.includes('<img'));
  assert.deepEqual(view.errors.filter(error => error.includes('food-unlisted')),
    ['Missing recorded object name: food-unlisted']);
  assert.deepEqual(view.errors.filter(error => error.includes('errand name')),
    [3, 5, 6, 7, 8].map(sequence => `Missing recorded errand name at event ${sequence}`));
  assert.equal(view.errors.length, 6, view.errors.join('\n'));
  assert.ok(view.errors.every(error => !/[一-鿿]/.test(error) && !ERRAND_IDENTITY.test(error)));
  view.state.events.forEach((entry, index) => {
    assert.doesNotMatch(entry.sum, ERRAND_IDENTITY);
    assert.doesNotMatch(view.run(`tlRow(S.events[${index}]).innerHTML`), ERRAND_IDENTITY);
  });
  // 事务内部身份只用于判定名称是否有效，不留在页面的索引里。
  assert.doesNotMatch(JSON.stringify([...view.state.summaries.values()]), ERRAND_IDENTITY);
});

test('current reminder wakes list delivered errands and preserve plan-only reminders', async t => {
  const due = epoch + 60;
  const view = await viewer([
    errandEvent('errand_reminded',errandSnapshot(),{},{occurred_at:due}),
    event('decision_started',{wakeup_id:'w-1',world_state_version:2,wake_reasons:['reminder_due']},{occurred_at:due}),
    event('decision_started',{wakeup_id:'w-2',world_state_version:2,wake_reasons:['reminder_due']},{occurred_at:due+60}),
  ], {catalog: MILK_CATALOG});
  t.after(() => view.close());
  assert.equal(view.summary(2),'唤醒开始 · v2 · 唤醒：提醒到点「买牛奶」');
  assert.equal(view.summary(3),'唤醒开始 · v2 · 唤醒：提醒到点');
  assert.deepEqual(view.errors, []);
});

test('midnight plan, search_session and assistant_session model requests are named by their recorded purpose', async t => {
  const request = {model: 'deepseek-flash', messages: []};
  const view = await viewer([
    event('model_request', {phase: 'request', purpose: 'plan_day', attempt: 2, request}),
    event('model_request', {phase: 'request', purpose: 'search_session', attempt: 1, request}),
    event('model_request', {phase: 'request', purpose: 'assistant_session', attempt: 1, request}),
    event('model_request', {phase: 'request', attempt: 1, request}),
  ]);
  t.after(() => view.close());
  assert.equal(view.summary(1), '零点计划模型请求 deepseek-flash · 第2次尝试');
  assert.equal(view.summary(2), '搜索子会话模型请求 deepseek-flash · 第1次尝试');
  assert.equal(view.summary(3), '个人助手子会话模型请求 deepseek-flash · 第1次尝试');
  assert.equal(view.summary(4), '模型请求 deepseek-flash · 第1次尝试');
});

test('ask_assistant requests and assistant_session trajectories render isolated sub-sessions and stage filters', async () => {
  const askTurn1 = {model: 'test-gpt-assistant', messages: [
    {role: 'system', content: '你是人物手机上的个人助手应用 ChatGPT。'},
    {role: 'user', content: '{"current_prompt":"帮我推荐清淡午饭","prior_turns":[]}'},
  ], tools: [{type: 'function', function: {name: 'query_memories'}},
    {type: 'function', function: {name: 'submit_assistant_reply'}}]};
  const askTurn2 = {model: 'test-gpt-assistant', messages: [
    ...askTurn1.messages,
    {role: 'assistant', content: '', reasoning_content: '先看今天饮食记忆。',
      tool_calls: [{id: 'a-1', type: 'function',
        function: {name: 'query_memories', arguments: '{"category":"饮食","time":"今天","keyword":null}'}}]},
    {role: 'tool', tool_call_id: 'a-1', content: '{"结果":[]}'},
  ], tools: askTurn1.tools};
  const askOther = {model: 'test-claude-assistant', messages: [
    {role: 'system', content: '你是人物手机上的个人助手应用 Claude。'},
    {role: 'user', content: '{"current_prompt":"那家店现在开门吗","prior_turns":[{"prompt":"吃什么","reply":"推荐柠檬茶"}]}'},
  ], tools: [{type: 'function', function: {name: 'search_places'}}]};
  const reply1 = {choices: [{message: {content: '', reasoning_content: '先看今天饮食记忆。',
    tool_calls: askTurn2.messages[2].tool_calls}}]};
  const reply2 = {choices: [{message: {content: '', reasoning_content: '给出建议。',
    tool_calls: [{id: 'a-2', type: 'function', function: {name: 'submit_assistant_reply',
      arguments: '{"reply":"推荐三杯咖啡的柠檬茶","referenced_goods_ids":["lemon-tea"],"referenced_place_ids":["cafe"]}'}}]}}]};
  const app = await viewer([
    event('action_requested', {tool_name: 'ask_assistant', request: {
      app: 'ChatGPT', prompt: '帮我推荐清淡午饭', new_chat: true}}),
    event('action_requested', {tool_name: 'ask_assistant', request: {
      app: 'Claude', prompt: '那家店现在开门吗 | 顺便看看配送费刚好超过二十四个字了', new_chat: false}}),
    event('model_request', {phase: 'request', purpose: 'assistant_session', call_id: 'ac-1', attempt: 1,
      request: askTurn1}, {event_id: 'a-head', wakeup_id: 'wakeup-ask-1', activity_id: 'ask-act-1'}),
    event('model_response', {phase: 'response', purpose: 'assistant_session', call_id: 'ac-1', response: reply1},
      {caused_by: ['a-head'], wakeup_id: 'wakeup-ask-1', activity_id: 'ask-act-1'}),
    event('model_request', {phase: 'request', purpose: 'assistant_session', call_id: 'ac-2', attempt: 1,
      request: askTurn2}, {event_id: 'a-next', wakeup_id: 'wakeup-ask-1', activity_id: 'ask-act-1'}),
    event('model_response', {phase: 'response', purpose: 'assistant_session', call_id: 'ac-2', response: reply2},
      {caused_by: ['a-next'], wakeup_id: 'wakeup-ask-1', activity_id: 'ask-act-1'}),
    event('model_request', {phase: 'request', purpose: 'assistant_session', call_id: 'ac-other', attempt: 1,
      request: askOther}, {event_id: 'a-other', wakeup_id: 'wakeup-ask-2', activity_id: 'ask-act-2'}),
  ], {catalog: withCatalog({apps: [
    {app_id: 'chatgpt', name: 'ChatGPT', role: 'assistant'},
    {app_id: 'claude', name: 'Claude', role: 'assistant'}]})});
  try {
    assert.equal(app.run('TOOL_LABELS.ask_assistant'), '咨询个人助手');
    assert.equal(app.run('KIND_LABELS.assistant'), '个人助手');
    assert.equal(app.summary(1), '请求 咨询个人助手 · 咨询 · ChatGPT · 新对话 · 帮我推荐清淡午饭');
    assert.equal(app.summary(2),
      '请求 咨询个人助手 · 咨询 · Claude · 追问 · 那家店现在开门吗 ｜ 顺便看看配送费刚好超过二十…');
    const items = app.run('ContextView.index()');
    assert.deepEqual(Array.from(items, item => item.stage),
      ['assistant_session', 'assistant_session', 'assistant_session']);
    const model = await app.run('ContextView.read(5)');
    assert.equal(model.current.stage, 'assistant_session');
    assert.equal(model.sessionItems.length, 2, 'Trajectory must isolate by activity_id');
    assert.equal(model.previous.seq, 3);
    await app.run('ContextView.select(5)');
    const html = app.get('#ctx-body').innerHTML;
    assert.ok(html.includes('个人助手子会话多源只读检索'));
    assert.ok(html.includes('个人助手子会话内部轨迹（活动 ask-act-1 · 共 2 轮）'));
    assert.ok(html.includes('检索步 1 · query_memories'));
    assert.ok(html.includes('检索步 2 · submit_assistant_reply（本轮响应）'));
    const traceHtml = /<details class="cx-trace">[\s\S]*?<\/details>/.exec(html)[0];
    assert.ok(!traceHtml.includes('ask-act-2') && !traceHtml.includes('data-context-seq="7"'));
    assert.ok(!html.includes('那家店现在开门吗'));
    await app.get('#ctx-stage').onchange({target: {value: 'assistant_session'}});
    assert.ok(app.get('#ctx-body').innerHTML.includes('个人助手子会话'));
    assert.equal(app.errors.length, 0, app.errors.join('\n'));
  } finally { app.close(); }
});

test('timeline renders assistant consultation summaries, detail cards, missing names and calendar jumps', async t => {
  const catalog = withCatalog({
    apps: [{app_id: 'chatgpt', name: 'ChatGPT', role: 'assistant'}, {app_id: 'meituan', name: '美团', role: 'content'}],
    goods: [{goods_id: 'beef-noodles', name: '牛肉面'}],
    locations: [{location_id: 'home', name: '家'}, {location_id: 'poi-cafe', name: '街角咖啡馆'}],
  });
  const answer = {
    reply: '建议去街角咖啡馆点一份牛肉面，<img src=x>顺便休息十分钟。',
    goods_rows: [{goods_id: 'beef-noodles', price_fen: 2800, store_id: 'poi-cafe', selling_app_id: 'meituan',
      available: false, unavailable_reason: '当前打烊'}, {goods_id: 'missing-goods', price_fen: 500}],
    place_rows: [{location_id: 'poi-cafe', kind: 'cafe', open_now: false, today_hours: '09:00–18:00'}],
  };
  const snap = (status, extra = {}) => ({activity_id: 'ask-tl-1', agent_id: 1, kind: 'assistant', location_id: 'home',
    started_at: epoch, planned_duration_seconds: 180, elapsed_seconds: status === 'completed' ? 180 : 0, status,
    data: {action: 'assistant', app_id: 'chatgpt', thread_turn: 2, new_chat: false,
      prompt: '现在还能点什么热食？', ...extra}});
  const req = {model: 'test-gpt', messages: [{role: 'system', content: '你是个人助手 ChatGPT。'},
    {role: 'user', content: '{"prompt":"现在还能点什么热食？"}'}]};
  const res = {choices: [{message: {content: '', tool_calls: [{id: 'c1', type: 'function',
    function: {name: 'submit_assistant_reply', arguments: '{}'}}]}}],
  usage: {prompt_tokens: 100, completion_tokens: 20, total_tokens: 120}};
  const view = await viewer([
    event('action_requested', {tool_name: 'ask_assistant', request: {
      app: 'ChatGPT', prompt: '现在还能点什么热食？', new_chat: false}}, {action_id: 'a-tl-1'}),
    event('action_accepted', {status: 'in_progress', activity: snap('active')},
      {action_id: 'a-tl-1', activity_id: 'ask-tl-1'}),
    event('action_result', {status: 'in_progress', message: 'Assistant consultation started',
      activity: snap('active')}, {action_id: 'a-tl-1', activity_id: 'ask-tl-1'}),
    event('model_request', {phase: 'request', purpose: 'assistant_session', call_id: 'c-tl', attempt: 1,
      request: req}, {event_id: 'req-tl-1', action_id: 'a-tl-1', activity_id: 'ask-tl-1'}),
    event('model_response', {phase: 'response', purpose: 'assistant_session', call_id: 'c-tl', response: res},
      {caused_by: ['req-tl-1'], action_id: 'a-tl-1', activity_id: 'ask-tl-1'}),
    event('activity_progress', {activity: snap('completed', {answer}), interval_start: epoch,
      interval_end: epoch + 180}, {action_id: 'a-tl-1', activity_id: 'ask-tl-1', occurred_at: epoch + 180}),
    event('action_result', {status: 'completed', message: 'Activity completed',
      activity: snap('completed', {answer})}, {action_id: 'a-tl-1', activity_id: 'ask-tl-1', occurred_at: epoch + 180}),
    event('action_requested', {tool_name: 'ask_assistant', request: {
      app: '未知助手', prompt: '被拒绝的请求原文', new_chat: true}}, {action_id: 'a-tl-rej'}),
    event('action_result', {status: 'cancelled', message: 'Activity cancelled',
      activity: {...snap('cancelled'), activity_id: 'ask-tl-2'}},
    {action_id: 'a-tl-2', activity_id: 'ask-tl-2', occurred_at: epoch + 240}),
  ], {catalog});
  t.after(() => view.close());
  assert.equal(view.summary(2), '已受理 · 咨询ChatGPT：现在还能点什么热食？ · 计划 3分 · 第 2 轮（追问）');
  assert.equal(view.summary(3), '结果 进行中 · Assistant consultation started · 咨询ChatGPT：现在还能点什么热食？ · 第 2 轮（追问）');
  assert.equal(view.summary(5),
    '个人助手子会话模型响应  · prompt 100 + completion 20 = 120 tokens · 调用 submit_assistant_reply');
  assert.equal(view.summary(7), '结果 已完成 · Activity completed · 咨询ChatGPT（第 2 轮（追问）） · ' +
    '回复：建议去街角咖啡馆点一份牛肉面，<img src=… · 推荐商品 2 项 · 推荐地点 1 项');
  assert.equal(view.summary(9), '结果 已取消 · Activity cancelled · 咨询ChatGPT（第 2 轮（追问）） · 没有答完');

  // 展开 model_request 仍以「查看上下文」作为首个按钮，同时附带「定位活动日历」与交互卡片。
  view.run('var reqRow = document.createElement("div")');
  await view.run('toggleDetail(reqRow, 4)');
  assert.equal(view.run('reqRow.nextElementSibling.children[0].textContent'), '查看上下文');
  assert.equal(view.run('reqRow.nextElementSibling.children[1].textContent'), '定位活动日历');
  const reqCard = view.run('reqRow.nextElementSibling.children[2].innerHTML');
  assert.ok(reqCard.includes('建议去街角咖啡馆点一份牛肉面，&lt;img src=x&gt;顺便休息十分钟。'));
  assert.ok(!reqCard.includes('<img src=x>'));
  assert.ok(reqCard.includes('名称缺失（missing-goods）'));

  // 展开结果事件提供「查看个人助手子会话」与「定位活动日历」按钮，点击「定位活动日历」可跳转到该咨询详情。
  view.run('var resRow = document.createElement("div")');
  await view.run('toggleDetail(resRow, 7)');
  assert.equal(view.run('resRow.nextElementSibling.children[0].textContent'), '查看个人助手子会话');
  assert.equal(view.run('resRow.nextElementSibling.children[1].textContent'), '定位活动日历');
  await view.run('resRow.nextElementSibling.children[1].onclick()');
  assert.equal(view.state.view, 'activities');
  assert.ok(view.get('#activity-detail').innerHTML.includes('咨询ChatGPT · 第 2 轮（追问） · 已完成'));

  // 未生成活动的孤立 ask_assistant 请求照常显示提问卡片。
  view.run('var rejRow = document.createElement("div")');
  await view.run('toggleDetail(rejRow, 8)');
  assert.ok(view.run('rejRow.nextElementSibling.children[0].innerHTML').includes('被拒绝的请求原文'));
  assert.deepEqual(view.errors, ['Missing recorded object name: missing-goods']);
});

test('activities page lists location sessions from the final world state', async t => {
  const session = (id, fields) => ({session_id: id, agent_id: 1, status: 'ended', activity_ids: [], ...fields});
  // 世界状态的活动条目都带自己的 activity_id：今天的导出是以它为键的对象，第二章之后是同样条目的数组。按键查在数组上
  // 查不到，按位置查两种都查不到；两种形状给出同样的会话表。
  const entries = [{activity_id: 'act-sleep', name: '睡觉（1月5日 00:00 起）'},
    {activity_id: 'act-walk', name: '步行前往菜饭骨头汤（1月5日 07:30 起）'},
    {activity_id: 'act-podcast', name: '听播客<节目>（1月5日 07:30 起）'}];
  for (const activities of [Object.fromEntries(entries.map(entry => [entry.activity_id, entry])), entries]) {
    await sessionsOf(t, session, activities);
  }
});

/** @brief 用给出的世界状态 activities（对象或数组）打开一份带四段地点会话的导出，核对活动页的会话表。 */
async function sessionsOf(t, session, activities) {
  const world = {
    activities,
    sessions: {
      'session-1-0002': session('session-1-0002', {kind: 'transit', origin_id: 'home', destination_id: 'poi-1',
        name: '去菜饭骨头汤的路上（1月5日 07:30 起）', started_at: epoch + 5400, ended_at: epoch + 6000,
        activity_ids: ['act-walk', 'act-podcast']}),
      'session-1-0001': session('session-1-0001', {kind: 'stay', location_id: 'home',
        name: '张江公寓（1月5日 00:00 起）', started_at: epoch, ended_at: epoch + 5400, activity_ids: ['act-sleep']}),
      'session-1-0003': session('session-1-0003', {kind: 'stay', location_id: 'poi-1', status: 'active',
        name: '菜饭骨头汤（1月5日 07:40 起）', started_at: epoch + 6000, ended_at: null, activity_ids: ['act-gone']}),
      'session-2-0001': session('session-2-0001', {agent_id: 2, kind: 'stay', location_id: 'home',
        name: '李明的家（1月5日 00:00 起）', started_at: epoch, ended_at: null, status: 'active'}),
    },
  };
  const view = await viewer([activity('action_accepted', 'act-sleep', {kind: 'sleep'}),
    activity('action_accepted', 'act-wait-2', {kind: 'interact'}, {agent_id: 2}),
    ...['act-walk','act-podcast'].map(id=>activity('action_accepted',id,
      {kind:'sleep',started_at:epoch+5400},{occurred_at:epoch+5400})),
    activity('action_accepted','act-gone',{kind:'sleep',started_at:epoch+6000},{occurred_at:epoch+6000}),
  ], {world});
  t.after(() => view.close());
  const rows = tableRows(view.activities(), 'session-table');
  assert.deepEqual(rows.map(cells => [cells[2], cells[3], cells[5], cells[6]]), [
    ['张江公寓（1月5日 00:00 起）', '停留', '已结束', '睡觉（1月5日 00:00 起）'],
    ['李明的家（1月5日 00:00 起）', '停留', '进行中', '0 项活动'],
    ['去菜饭骨头汤的路上（1月5日 07:30 起）', '路上', '已结束',
      '步行前往菜饭骨头汤（1月5日 07:30 起）、听播客&lt;节目&gt;（1月5日 07:30 起）'],
    ['菜饭骨头汤（1月5日 07:40 起）', '停留', '进行中', '1 项活动'],
  ]);
  view.get('#agent-filter').value = '2';
  assert.deepEqual(tableRows(view.activities(), 'session-table').map(cells => cells[2]),
    ['李明的家（1月5日 00:00 起）']);
}

test('runs without location sessions render no session table', async t => {
  const view = await viewer([activity('action_accepted', 'act-sleep', {kind: 'sleep'})]);
  t.after(() => view.close());
  assert.ok(!view.activities().includes('地点会话'));
});

test('unknown app and location names are explicit and logged in English', async t => {
  const view = await viewer([
    activity('action_accepted','watch',{kind:'interact',location_id:'home',
      data:{action:'interact',app_id:'app-missing',content_id:'c-article'}}),
    activity('action_accepted','travel',{kind:'travel',destination_id:'poi-missing'}),
    activity('action_accepted','sleep',{kind:'sleep'}),
  ]);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()),
    ['使用名称缺失（app-missing）《测试文章》','→ 名称缺失（poi-missing）','—']);
  assert.ok(view.errors.some(error => error.includes('app-missing')));
  assert.ok(view.errors.some(error => error.includes('poi-missing')));
  assert.ok(view.errors.every(error => !/[一-鿿]/.test(error)));
});

test('reload clears recorded names and missing-name diagnostics', async t => {
  const watch = app => activity('action_accepted', `watch-${app}`, {kind: 'interact', location_id: 'home',
    data: {action: 'interact', app_id: app, content_id: 'c-article'}});
  const view = await viewer([watch('missing')]);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), ['使用名称缺失（missing）《测试文章》']);
  assert.deepEqual(view.errors, ['Missing recorded object name: missing']);
  // 下一份库的冻结目录只登记了 missing 这个 app：上一份库的名称（哔哩哔哩）不再有，上一份库的缺名记录也清空。
  const next = {apps: [{app_id: 'missing', name: '支付宝'}], contents: [{content_id: 'c-article', title: '测试文章'}],
    goods: [], locations: [{location_id: 'home', name: '家'}]};
  await view.reload([watch('missing'), watch('bilibili')], {directories: [runDirectory(next)]});
  assert.deepEqual(targets(view.activities()), ['使用支付宝《测试文章》', '使用名称缺失（bilibili）《测试文章》']);
  assert.deepEqual([...view.state.missingNames], ['bilibili']);
  assert.deepEqual(view.errors, ['Missing recorded object name: missing', 'Missing recorded object name: bilibili']);
});

test('raw app identifiers cannot become user-facing names or titles', async t => {
  const view=await viewer([
    activity('action_accepted','watch',{kind:'interact',location_id:'home',
      data:{action:'interact',app_id:'app-raw',content_id:'c-article'}}),
  ]);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()),['使用名称缺失（app-raw）《测试文章》']);
  assert.equal(view.summary(1), '已受理 · 使用名称缺失（app-raw）《测试文章》 · 计划 10分');
  assert.equal(view.errors.length,1);
});

test('names are escaped in activities timeline and economy without changing stored events', async t => {
  const name = '<img src=x onerror=alert(1)>&"\'';
  const escaped = '&lt;img src=x onerror=alert(1)&gt;&amp;&quot;&#39;';
  const catalog = withCatalog({goods: [{goods_id: 'goods-html', name}], locations: [{location_id: 'poi-html', name}],
    apps: [{app_id: 'app-html', name}], contents: [{content_id: 'content-html', title: name}]});
  const view = await viewer([
    activity('action_accepted', 'unsafe-title', {kind: 'interact', location_id: 'home', content_title: name,
      data: {action: 'interact', app_id: 'app-html', content_id:'content-html'}}),
    activity('action_accepted', 'unsafe-location', {kind: 'travel', destination_id: 'poi-html'}),
    event('action_result', {status: 'completed', data: {
      orders: [{goods_id: 'goods-html', total_price_fen: 100, payment_app_id: null}]}}),
    event('environment_event',{kind:'purchase_payment'},{resource_changes:{'account:agent:1':-100,'account:external:scenario':100}}),
  ],{world: {agents:{1:{name}}}, catalog});
  t.after(() => view.close());
  const timeline = view.run('tlRow(S.events[0]).innerHTML');
  for (const markup of [view.activities(), timeline, view.economy()]) {
    assert.ok(markup.includes(escaped));
    assert.ok(!markup.includes('<img'));
  }
  assert.equal(JSON.parse(await view.run('fetchBody(1)')).data.activity.content_title, name);
  assert.ok(view.summary(1).includes(name));
});

test('body curves read current observation values rather than obsolete body fields', async t => {
  const view = await viewer([
    event('observation', {balance_fen: 1000, body: {values: {
      energy_kcal: 1356.25, sleep_deficit_hours: 1.875, relaxation_need: 0.3, social_need: 0.4,
    }}, active_activities: [{kind: 'interact'}, {kind: 'interact'}]}),
    event('observation', {balance_fen: 900, body: {values: {
      energy_kcal: 1230, sleep_deficit_hours: 2.5, relaxation_need: 0.5, social_need: 0.6,
    }}}, {occurred_at: epoch + 60}),
  ]);
  t.after(() => view.close());
  assert.deepEqual(JSON.parse(JSON.stringify(view.state.obs.map(({en, sl, et, so}) => [en, sl, et, so]))), [
    [1356.25, 1.875, 0.3, 0.4], [1230, 2.5, 0.5, 0.6],
  ]);
  assert.ok(view.body().includes('睡眠缺口 sleep_deficit_hours'));
  assert.ok(view.body().includes('放松需要 relaxation_need'));
  assert.ok(view.body().includes('社交需要 social_need'));
  assert.ok(view.summary(1).includes('1356kcal'));
  assert.ok(view.summary(1).includes('进行中：互动、互动'));
});

test('memory page shows stored episode text without requiring a directory upload', async t => {
  const view = await viewer([
    event('memory_updated', {operation: 'append_episodes',
      created_episode_ids: ['m-1', 'm-2'], merged_episode_ids: [], episodes: [
      {id: 'm-1', type: 'routine', text: '今天先完成工作。'},
      {id: 'm-2', type: 'preference', text: '<img src=x onerror=alert(1)>'},
    ]}),
  ]);
  t.after(() => view.close());
  const markup = view.memory();
  assert.ok(markup.includes('今天先完成工作。'));
  assert.ok(markup.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!markup.includes('<img'));
  assert.ok(markup.includes('人物记忆正文（2 条）'));
  assert.ok(!markup.includes('展开 episode ID'));
  assert.ok(view.summary(1).includes('2 段记忆'));
});

test('a memory update summary reads the operation and episode counts only', async t => {
  const view = await viewer([
    event('memory_updated', {operation: 'append_episodes', created_episode_ids: ['m_000001'],
      merged_episode_ids: ['m_000002'], consolidated: true, episodes: [
      {id: 'm_000001', type: 'routine', text: '早上吃了包子。'},
      {id: 'm_000002', type: 'routine', text: '中午吃了面。'},
    ]}),
  ]);
  t.after(() => view.close());
  // 概要只取操作与两组条目编号；事件里即使带 consolidated: true 也不显示「已巩固」。
  assert.equal(view.summary(1), '记忆更新 · 追加记忆片段 · 2 段记忆');
  assert.deepEqual(Object.keys(view.state.summaries.get(1)), ['op', 'created', 'merged']);
});

test('activity lanes preserve simultaneous actions and pauses using settled intervals', async t => {
  const first = 'action-a', second = 'wait-b';
  const action = {action: 'interact', app_id: null, content_id: null};
  const view = await viewer([
    activity('action_accepted', first, {kind: 'interact', data: action, started_at: epoch + 60},
      {occurred_at: epoch + 60}),
    activity('action_accepted', second, {kind: 'interact', started_at: epoch + 90},
      {occurred_at: epoch + 90}),
    activity('activity_progress', first, {kind: 'interact', data: action, started_at: epoch + 60},
      {occurred_at: epoch + 180, data: {activity: {
        activity_id: first, kind: 'interact', data: action, started_at: epoch + 60,
      }, interval_start: epoch + 60, interval_end: epoch + 180}}),
    activity('activity_progress', second, {kind: 'interact', started_at: epoch + 90},
      {occurred_at: epoch + 150, data: {activity: {
        activity_id: second, kind: 'interact', started_at: epoch + 90,
      }, interval_start: epoch + 90, interval_end: epoch + 150}}),
    activity('activity_progress', first, {kind: 'interact', data: action, started_at: epoch + 60},
      {occurred_at: epoch + 240, data: {activity: {
        activity_id: first, kind: 'interact', data: action, started_at: epoch + 60,
      }, interval_start: epoch + 210, interval_end: epoch + 240}}),
  ]);
  t.after(() => view.close());
  const actionRow = view.state.acts.find(row => row.aid === first);
  const wait = view.state.acts.find(row => row.aid === second);
  assert.equal(actionRow.actualSeconds, 150);
  assert.equal(wait.actualSeconds, 60);
  assert.deepEqual(JSON.parse(JSON.stringify(actionRow.intervals)),
    [[epoch + 60, epoch + 180], [epoch + 210, epoch + 240]]);
  assert.deepEqual(JSON.parse(JSON.stringify(wait.intervals)), [[epoch + 90, epoch + 150]]);
  const markup = view.activities();
  assert.equal((markup.match(/class="act-lane-bar"/g) || []).length, 3);
  assert.ok(markup.includes('同一时间轴上的条块表示实际执行区间'));
});

/** @brief 一条运行输入警告，按清单条目形状 {code, agent_id, message, details}。 */
function inputWarning(code, agent_id, message) {
  return {code, agent_id, message, details: {}};
}

/** @brief 总览中「运行输入警告」卡片的标记（到下一张卡片「事件类型分布」为止）。 */
function warningCard(markup) {
  return markup.slice(markup.indexOf('运行输入警告'), markup.indexOf('事件类型分布'));
}

/** @brief 警告表逐行的归属、警告码与说明（去掉标签后的文字，实体保持转义）。 */
function warningRows(markup) {
  return tableRows(markup, 'warning-table').map(cells => cells.map(cell => cell.replace(/<[^>]*>/g, '').trim()));
}

/** @brief 打开一份导出，同时拖入给出的顶层文件与目录（与拖入时同一入口）；顶层另带用例文件冻结的目录素材，清单登记的
 *  正是它们。options 是其余的导出选项（如导出清单里冻结的运行清单 frozen）。 */
async function loadedViewer(t, files, directories = [], events = [event('observation', {})], options = {}) {
  const view = await viewer(events, {...options, files: [...files, ...assetFiles()], directories});
  t.after(() => view.close());
  return view;
}

test('overview lists every frozen input warning under its person or at scenario level with code and message', async t => {
  const source = readFileSync(path.join(__dirname, '../../../src/worldmock/configuration/inputs/warnings.py'), 'utf8')
    .replace(/\r\n/g, '\n');
  const codes = [.../InputWarningCode = Literal\[\n([\s\S]*?)\n\]/.exec(source)[1].matchAll(/"([A-Z_]+)"/g)]
    .map(match => match[1]);
  assert.deepEqual(codes, ['CONTENT_EMPTY_WITH_MEDIA_TASTES', 'LOCATION_NAME_SUSPICIOUS']);
  const [personal, scenario] = codes;
  // 清单顺序故意打乱：人物 2 的警告在前，一条场景级夹在两人之间；页面按人物编号、再场景级排列。
  const warnings = [
    inputWarning(personal, 2, `李明：${personal}`),
    inputWarning(scenario, null, '地点 poi-1 的显示名「肯德基<东经121.50°>」带坐标。'),
    inputWarning(personal, 1, `陈曦：${personal}`),
  ];
  const view = await loadedViewer(t, [droppedFile('manifest.json', runManifest({input_warnings: warnings}))]);
  const card = warningCard(view.overview());
  assert.deepEqual(warningRows(card), [
    ['陈曦', personal, `陈曦：${personal}`], ['李明', personal, `李明：${personal}`],
    ['场景级', scenario, '地点 poi-1 的显示名「肯德基&lt;东经121.50°&gt;」带坐标。'],
  ]);
  assert.deepEqual(new Set(warningRows(card).map(row => row[1])), new Set(codes));
  assert.ok(card.includes('共 3 条：人物 2 条、场景级 1 条') && card.includes('manifest.json'));
  assert.ok(!card.includes('<东经'));
  view.get('#agent-filter').value = '2';
  const filtered = warningCard(view.overview());
  assert.deepEqual(warningRows(filtered).map(row => row[0]), ['李明', '场景级']);
  assert.ok(filtered.includes('当前筛选 2 条'));
  assert.deepEqual(view.errors, []);
  const firstOnly = await loadedViewer(t, [droppedFile('manifest.json',
    runManifest({input_warnings: warnings.filter(item => item.agent_id === 1)}))]);
  firstOnly.get('#agent-filter').value = '2';
  const none = warningCard(firstOnly.overview());
  assert.ok(none.includes('所选人物没有输入警告') && none.includes('当前筛选 0 条') && !none.includes('warning-table'));
});

test('warnings that were not computed or are empty are stated, and without a dropped run manifest the export\'s frozen copy is the source', async t => {
  const states = [
    [runManifest({input_warnings: null}), '未计算：清单的 input_warnings 为 null（引擎直驱建立的运行）'],
    [runManifest(), '未计算：运行清单没有 input_warnings 键（清单早于运行输入警告）'],
    [runManifest({input_warnings: []}), '无输入警告'],
  ];
  for (const [manifest, statement] of states) {
    const card = warningCard((await loadedViewer(t, [droppedFile('manifest.json', manifest)])).overview());
    assert.ok(card.includes(statement), statement);
    assert.ok(card.includes('来源') && card.includes('manifest.json'), statement);
    assert.ok(!card.includes('warning-table') && !card.includes('未读取'), statement);
  }
  const bare = warningCard((await loadedViewer(t, [])).overview());
  assert.ok(bare.includes('未计算：运行清单没有 input_warnings 键（清单早于运行输入警告）'), bare);
  assert.ok(bare.includes('manifest.json · frozen_run_manifest'), bare);
  assert.ok(!bare.includes('未读取') && !bare.includes('无输入警告'));
  const malformed = await loadedViewer(t, [droppedFile('manifest.json', runManifest({input_warnings: {}}))]);
  assert.ok(warningCard(malformed.overview()).includes('不是列表'));
  assert.ok(malformed.errors.some(error => error.includes('neither a list nor null')));
});

test('the run manifest is bound to the export\'s run, the run directory copy is preferred over the export copy and other runs are ignored', async t => {
  const child = runManifest({branch_kind: 'resume', parent_run_id: 'parent-run',
    input_warnings: [inputWarning('CONTENT_EMPTY_WITH_MEDIA_TASTES', 1, '子运行清单冻结的警告')]});
  const frozen = {...child, input_warnings: [inputWarning('CONTENT_EMPTY_WITH_MEDIA_TASTES', 1, '导出清单中的副本')]};
  // 恢复链的导出以父运行的事件开头，导出清单与运行清单才是本运行；同目录的 LabelKit 输入清单也写着本运行的 run_id。
  const run = directoryHandle('resumed', [
    directoryHandle('labelkit-input', [fileHandle('manifest.json',
      {schema_version: 1, run_id: 'viewer-test-run', agent_id: 1})]),
    fileHandle('manifest.json', child),
    directoryHandle('agents', [directoryHandle('agent_0001', [
      fileHandle('MEMORY.md', '今天把纪要交了。')])]),
  ]);
  const parent = droppedFile('manifest.json', runManifest({input_warnings: []}, 'parent-run'));
  const resumed = [event('observation', {}, {run_id: 'parent-run'}), event('observation', {})];
  const view = await loadedViewer(t, [parent], [run], resumed, {frozen});
  assert.equal(view.state.runId, RUN_ID, 'the export names the run; the first event belongs to the parent run');
  const card = warningCard(view.overview());
  assert.deepEqual(warningRows(card), [['陈曦', 'CONTENT_EMPTY_WITH_MEDIA_TASTES', '子运行清单冻结的警告']]);
  assert.ok(card.includes('resumed/manifest.json') && !card.includes('frozen_run_manifest'));
  assert.equal(view.state.memFiles['1'].memoryMd, '今天把纪要交了。');
  // 运行清单在前、导出清单在后时同样取运行清单本身。
  const exported = view.exported;
  await view.run('openExport')([droppedFile('manifest.json', child), ...exported.files, ...assetFiles()], [],
    () => {});
  assert.deepEqual(warningRows(warningCard(view.overview())),
    [['陈曦', 'CONTENT_EMPTY_WITH_MEDIA_TASTES', '子运行清单冻结的警告']]);

  const exportOnly = await loadedViewer(t, [], [], undefined, {frozen});
  const copy = warningCard(exportOnly.overview());
  assert.deepEqual(warningRows(copy), [['陈曦', 'CONTENT_EMPTY_WITH_MEDIA_TASTES', '导出清单中的副本']]);
  assert.ok(copy.includes('manifest.json · frozen_run_manifest'));

  // 别的运行的清单与读不出的清单都不采用，来源仍是导出清单里冻结的副本。
  const strangers = await loadedViewer(t, [parent, droppedFile('manifest.json', '{"run_id": "viewer-test-run"')]);
  const strangerCard = warningCard(strangers.overview());
  assert.ok(strangerCard.includes('manifest.json · frozen_run_manifest'), strangerCard);
  assert.equal(strangers.state.runManifest.frozen, true);
  assert.ok(strangers.errors.some(error => error.startsWith('Unreadable manifest file')));
  assert.ok(strangers.errors.every(error => !/[一-鿿]/.test(error)));
});

test('reloading another export drops the previous run manifest and its warnings', async t => {
  const view = await loadedViewer(t, [droppedFile('manifest.json',
    runManifest({input_warnings: [inputWarning('CONTENT_EMPTY_WITH_MEDIA_TASTES', 1, '上一份库的警告')]}))]);
  assert.equal(warningRows(warningCard(view.overview())).length, 1);
  await view.reload([event('observation', {})], {files: []});
  const card = warningCard(view.overview());
  assert.ok(card.includes('未计算：运行清单没有 input_warnings 键（清单早于运行输入警告）'), card);
  assert.ok(!card.includes('上一份库的警告'));
  assert.equal(view.state.runManifest.frozen, true);
});

test('money uses authoritative envelope changes once and allows signed external balances', async t => {
  const view=await viewer([
    event('action_result',{status:'in_progress',data:{orders:[{goods_id:'milk',total_price_fen:100}]}}),
    event('environment_event',{kind:'purchase_payment'},{resource_changes:{'account:agent:1':-100,'account:external:scenario':100}}),
    event('environment_event',{kind:'payment_notification'}),
    event('observation',{balance_fen:900}),
  ],{world: {accounts:{'agent:1':900,'external:scenario':-900}}});
  t.after(()=>view.close());
  const markup=view.economy();
  assert.ok(markup.includes('共 2 条'));
  assert.equal((markup.match(/购买付款/g)||[]).length,2);
  assert.ok(markup.includes('外部账户'));
  assert.ok(markup.includes('-9.00'));
});

test('an aggregate acceptance keeps both actual travel and interaction activities', async t => {
  const travel={activity_id:'travel',kind:'travel',started_at:epoch,status:'active',elapsed_seconds:0,
    destination_id:'store',travel_method_id:'walking',data:{action:'travel'}};
  const interaction={activity_id:'watch',kind:'interact',started_at:epoch,status:'active',elapsed_seconds:0,
    location_id:'home',data:{action:'interact',app_id:'bilibili',content_id:'c-article'}};
  const view=await viewer([
    event('action_accepted',{data:{activities:[travel,interaction]}}),
  ]);
  t.after(()=>view.close());
  // 聚合受理里的出行活动同样带出行方式身份，活动行在目的地前写出行方式名称；app 使用写统一写法。
  assert.deepEqual(targets(view.activities()),['步行 · → 四季便利','使用哔哩哔哩《测试文章》']);
  assert.deepEqual(view.errors,[]);
});

test('SQLite content snapshots without retired title display actual content', async t => {
  const place={kind:'interact',location_id:'home',content_title:'晚间阅读',
    data:{action:'interact',app_id:null,content_id:'evening-reading'}};
  const app={kind:'interact',location_id:'home',content_title:'数据分析课程',
    data:{action:'interact',app_id:'bilibili',content_id:'analysis-course'}};
  const view=await viewer([
    activity('action_accepted','place-content',place),
    activity('activity_progress','place-content',{...place,status:'completed',ended_at:epoch+120}),
    activity('action_accepted','app-content',app),
  ], {catalog: withCatalog({contents: [{content_id: 'evening-reading', title: '晚间阅读'},
    {content_id: 'analysis-course', title: '数据分析课程'}]})});
  t.after(()=>view.close());
  assert.equal(view.run("q(\"SELECT json_extract(body,'$.data.activity.content_title') AS content FROM events WHERE event_seq=1\")[0].content"),'晚间阅读');
  assert.equal(view.run("q(\"SELECT COUNT(*) AS present FROM events WHERE json_type(body,'$.data.activity.title') IS NOT NULL\")[0].present"),0);
  // 标题按内容身份取冻结目录。
  assert.deepEqual(targets(view.activities()),['在家：晚间阅读','使用哔哩哔哩《数据分析课程》']);
  assert.ok(view.summary(1).includes('在家：晚间阅读'));
  assert.ok(view.summary(2).includes('在家：晚间阅读'));
  assert.ok(view.summary(3).includes('使用哔哩哔哩《数据分析课程》'));
  for(const sequence of [1,2,3]){
    assert.ok(!Object.hasOwn(JSON.parse(await view.run(`fetchBody(${sequence})`)).data.activity,'title'));
  }
  assert.deepEqual(view.errors,[]);
});

/* ---------- 统一显示写法：名称只取这次运行冻结的环境目录 ---------- */

/** @brief 用给出的目录原文（素材名到文本）搭一个运行目录：assets 里以摘要为文件名放这些文本，清单登记它们；
 *  adjust 改写清单登记的 environment_assets。 */
function catalogRun(texts, adjust = assets => assets) {
  const assets = {}, entries = [];
  for (const [asset, text] of Object.entries(texts)) {
    const sha256 = createHash('sha256').update(text, 'utf8').digest('hex');
    assets[asset] = {sha256, size_bytes: Buffer.byteLength(text, 'utf8'), media_type: 'text/plain',
      source: {kind: 'environment_input', path: asset}};
    entries.push(fileHandle(sha256, text));
  }
  return directoryHandle('run', [fileHandle('manifest.json', {...runManifest(), environment_assets: adjust(assets)}),
    directoryHandle('assets', entries)]);
}

/** @brief 用例文件 catalog 冻结后的各份目录原文（素材名到文本）。 */
function caseTexts() {
  const frozen = frozenCatalog();
  return Object.fromEntries(Object.entries(frozen.assets).map(([asset, reference]) =>
    [asset, frozen.files.find(file => file.name === reference.sha256).text]));
}

/** @brief 要读名称的三项活动：用哔哩哔哩看《测试文章》、驾车去公司、步行去带分店的快递驿站。 */
function namedActivities() {
  return [
    activity('action_accepted', 'watch', {kind: 'interact', location_id: 'home',
      data: {action: 'interact', app_id: 'bilibili', content_id: 'c-article'}}),
    activity('action_accepted', 'drive', {kind: 'travel', location_id: 'home', destination_id: 'office',
      travel_method_id: 'driving', data: {action: 'travel'}}),
    activity('action_accepted', 'walk', {kind: 'travel', location_id: 'office', destination_id: 'parcel-station-south',
      travel_method_id: 'walking', data: {action: 'travel'}}),
  ];
}
/** @brief 三项活动在名称都读到时的「目标」。 */
const NAMED = ['使用哔哩哔哩《测试文章》', '驾车 · → 公司', '步行 · → 快递驿站（南门）'];
/** @brief 四份必需目录的素材名。 */
const REQUIRED_CATALOGS = ['catalog/app-catalog.jsonl', 'catalog/content-catalog.jsonl',
  'catalog/merchant-catalog.jsonl', 'catalog/location.jsonl'];
/** @brief 用例文件冻结时运行清单登记的全部五份目录（四份必需与出行方式）。 */
const CATALOG_FILES = [...REQUIRED_CATALOGS, 'catalog/travel-method.jsonl'];

/** @brief 从当天选择器及真实条块读取活动分组；分组身份与实际占用的显示行互不等同。 */
function activityGroups(markup) {
  const choices = [...markup.matchAll(/<option value="(\d+)"[^>]*>([^<]*)<\/option>/g)]
    .filter(match => match[2].includes(' · '));
  const bar = /<button class="act-lane-bar" style="left:([^%]*)%;width:([^%]*)%;[^"]*"\s*title="([^"]*)"\s*data-calendar-row="(\d+)"/g;
  const bars = [...markup.matchAll(bar)];
  return choices.map(([,index,text]) => ({label:text.split(' · ').slice(2).join(' · '),
    bars:bars.filter(match=>match[4]===index).map(([,left,width,title])=>({left,width,title}))}));
}

/** @brief 总览「对象名称」卡片的完整标记，缺的素材名以「、」相连。 */
function catalogCard(missing) {
  return `<div class="card"><h3 style="margin-top:0">对象名称</h3><div class="hint">未读到这次运行冻结的环境目录（缺 ` +
    `${missing.join('、')}），对象名称显示为「名称缺失（身份）」。请把整个导出目录拖入：` +
    `其中的 manifest.json 与 assets 目录都要在。</div></div>`;
}

test('catalog names are read from the frozen assets named by the run manifest', async t => {
  const opened = async options => {
    const view = await viewer(namedActivities(), options);
    t.after(() => view.close());
    return view;
  };
  // 运行目录：清单 environment_assets 登记的摘要在 assets 目录里找到五份目录文件。
  const view = await opened();
  assert.deepEqual(targets(view.activities()), NAMED);
  assert.ok(!view.overview().includes('对象名称'));
  assert.deepEqual(view.errors, []);
  // 顶层选中的、文件名恰为摘要的素材同样被采用（清单是同时选中的 manifest.json）。
  const topLevel = await opened({files: [droppedFile('manifest.json', runManifest()), ...assetFiles()]});
  assert.deepEqual(targets(topLevel.activities()), NAMED);
  assert.deepEqual(topLevel.errors, []);
  // 同一个摘要记到两次（例如运行目录和导出目录一起拖入）取先遇到的那个：这里先遇到的那份把哔哩哔哩写成同字节数的「哔哩哔哔」。
  const appsSha = frozenCatalog().assets['catalog/app-catalog.jsonl'].sha256;
  const variant = caseTexts()['catalog/app-catalog.jsonl'].replace('哔哩哔哩', '哔哩哔哔');
  const copy = () => directoryHandle('copy', [directoryHandle('assets', [fileHandle(appsSha, variant)])]);
  assert.equal(targets((await opened({directories: [copy(), runDirectory()]})).activities())[0],
    '使用哔哩哔哔《测试文章》');
  assert.equal(targets((await opened({directories: [runDirectory(), copy()]})).activities())[0],
    '使用哔哩哔哩《测试文章》');
  // 别的运行的清单不被采用：名称经导出清单里冻结的本运行清单，在同一次拖入的素材里读到。
  const stranger = directoryHandle('other', [fileHandle('manifest.json', runManifest({}, 'another-run')),
    directoryHandle('assets', frozenCatalog().files.map(file => fileHandle(file.name, file.text)))]);
  const foreign = await opened({directories: [stranger]});
  assert.deepEqual(targets(foreign.activities()), NAMED);
  assert.equal(foreign.state.runManifest.frozen, true);
  assert.deepEqual(foreign.errors, []);
  // 环境没有出行方式目录时清单里没有这个键，不算缺失；步行仍写「步行」。
  const {travel_methods: methods, ...withoutMethods} = CASES.catalog;
  assert.ok(methods.length);
  const walking = await viewer([namedActivities()[2]], {catalog: withoutMethods});
  t.after(() => walking.close());
  assert.deepEqual(targets(walking.activities()), ['步行 · → 快递驿站（南门）']);
  assert.ok(!walking.overview().includes('对象名称'));
  assert.deepEqual(walking.errors, []);
  // 文件选择框不限扩展名：素材文件没有扩展名，导出的 manifest.json 与 events.jsonl 按文件名认。
  const page = readFileSync(path.join(ROOT, 'tools/run-viewer.html'), 'utf8');
  assert.match(page, /<input type="file" id="file-input" multiple>/);
  assert.doesNotMatch(page, /id="file-input"[^>]*accept=/);
});

test('export directories supply the same names through frozen_run_manifest', async t => {
  // 导出目录（events.jsonl、manifest.json 与 assets）；结构号不读，30 天那次运行的导出是 6，照样打开。
  const view = await viewer(namedActivities(), {exportFields: {schema_version: 6}});
  t.after(() => view.close());
  assert.equal(view.state.runManifest.frozen, true);
  assert.equal(view.state.runManifest.path, 'export/manifest.json');
  assert.deepEqual(targets(view.activities()), NAMED);
  assert.ok(!view.overview().includes('对象名称'));
  assert.deepEqual(view.errors, []);
});

test('a catalog file that is absent or has the wrong size is treated as missing and logged in English', async t => {
  const opened = async options => {
    const view = await viewer(namedActivities(), options);
    t.after(() => view.close());
    return view;
  };
  // 只给导出清单与 events.jsonl、不带 assets：清单登记的五份目录文件（四份必需与出行方式）都写缺失，全部对象名缺失，
  // 每个身份一次英文错误，总览出现「对象名称」卡片，列出四份必需目录。
  const bare = await opened({files: []});
  assert.deepEqual(targets(bare.activities()), ['使用名称缺失（bilibili）《名称缺失（c-article）》',
    '名称缺失（driving） · → 名称缺失（office）', '步行 · → 名称缺失（parcel-station-south）']);
  const bareErrors = [...CATALOG_FILES.map(asset => `Frozen catalog file is missing: ${asset}`),
    ...['bilibili', 'c-article', 'driving', 'office', 'parcel-station-south']
      .map(identity => `Missing recorded object name: ${identity}`)].sort();
  assert.deepEqual([...bare.errors].sort(), bareErrors);
  assert.ok(bare.overview().includes(catalogCard(REQUIRED_CATALOGS)));
  const texts = caseTexts();
  const resized = asset => assets => ({...assets,
    [asset]: {...assets[asset], size_bytes: assets[asset].size_bytes + 1}});
  const cases = [
    // 字节数与清单不符：只核对字节数，不重算摘要；这一份按缺失处理。
    [catalogRun(texts, resized('catalog/app-catalog.jsonl')),
      'Frozen catalog file size disagrees with the run manifest: catalog/app-catalog.jsonl',
      ['使用名称缺失（bilibili）《测试文章》', ...NAMED.slice(1)], ['bilibili']],
    // 某一行不是 JSON 对象：整份读不了。
    [catalogRun({...texts, 'catalog/location.jsonl': `${texts['catalog/location.jsonl']}[1, 2]\n`}),
      'Frozen catalog file is unreadable: catalog/location.jsonl',
      [NAMED[0], '驾车 · → 名称缺失（office）', '步行 · → 名称缺失（parcel-station-south）'],
      ['office', 'parcel-station-south']],
    [catalogRun({...texts, 'catalog/content-catalog.jsonl': `${texts['catalog/content-catalog.jsonl']}not json\n`}),
      'Frozen catalog file is unreadable: catalog/content-catalog.jsonl',
      ['使用哔哩哔哩《名称缺失（c-article）》', ...NAMED.slice(1)], ['c-article']],
    // 清单的 environment_assets 里没有四份必需目录之一。
    [catalogRun(texts, ({'catalog/merchant-catalog.jsonl': dropped, ...rest}) => rest),
      'Frozen catalog file is missing: catalog/merchant-catalog.jsonl', NAMED, []],
  ];
  for (const [directory, error, expected, missing] of cases) {
    const view = await opened({directories: [directory]});
    assert.deepEqual(targets(view.activities()), expected, error);
    assert.deepEqual(view.errors, [error, ...missing.map(identity => `Missing recorded object name: ${identity}`)]);
    assert.ok(view.overview().includes(catalogCard([error.split(': ')[1]])), error);
  }
  // 清单登记的可选出行方式文件不在同一次拖入的文件里：照缺失处理并写英文错误；它不是必需目录，总览不出卡片。
  const methods = await opened({directories: [catalogRun(texts, assets => ({...assets,
    'catalog/travel-method.jsonl': {...assets['catalog/travel-method.jsonl'], sha256: 'f'.repeat(64)}}))]});
  assert.deepEqual(targets(methods.activities()), [NAMED[0], '名称缺失（driving） · → 公司', NAMED[2]]);
  assert.deepEqual(methods.errors, ['Frozen catalog file is missing: catalog/travel-method.jsonl',
    'Missing recorded object name: driving']);
  assert.ok(!methods.overview().includes('对象名称'));
  // 换一份导出时名称表一起清空：下一份导出不带 assets 时名称全部缺失。
  const reloaded = await opened();
  assert.deepEqual(targets(reloaded.activities()), NAMED);
  await reloaded.reload(namedActivities(), {files: []});
  assert.deepEqual(targets(reloaded.activities()), targets(bare.activities()));
  assert.deepEqual([...reloaded.errors].sort(), bareErrors);
  assert.ok(reloaded.overview().includes(catalogCard(REQUIRED_CATALOGS)));
  for (const view of [bare, reloaded]) assert.ok(view.errors.every(text => !/[一-鿿]/.test(text)));
});

test('observation names are never used', async t => {
  // 观察里写着 app、内容、商品、地点与各种绑定的名称，也不被读取：只给数据库时对象名仍然缺失。
  const observed = event('observation', {
    apps: [{app_id: 'bilibili', name: '哔哩哔哩'}], contents: [{content_id: 'c-article', action: 'interact',
      title: '测试文章'}], goods: [{goods_id: 'beef-noodles', name: '牛肉面'}],
    locations: [{location_id: 'office', name: '公司'}, {location_id: 'parcel-station-south', name: '快递驿站'}],
    interaction_bindings: [{object_id: 'bilibili', object: '哔哩哔哩'}],
    errand_item_bindings: [{name: '牛肉面', product_id: 'beef-noodles'}],
    catalog_bindings: [{object: '公司', kind: 'location', object_id: 'office', actions: [
      {action: 'travel', detail: '驾车', note: null, travel_method_id: 'driving'}]}]});
  const view = await viewer([observed, ...namedActivities(),
    errandEvent('errand_registered', errandSnapshot({product_id: 'beef-noodles'}))], {files: []});
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), ['使用名称缺失（bilibili）《名称缺失（c-article）》',
    '名称缺失（driving） · → 名称缺失（office）', '步行 · → 名称缺失（parcel-station-south）']);
  assert.equal(view.summary(5), '世界事件 · 事务记下 · 「买牛奶」 · 商品 名称缺失（beef-noodles）');
  assert.ok(view.errors.includes('Missing recorded object name: beef-noodles'));
});

test('activity table lanes and timeline write the shared wording and keep the kind label', async t => {
  const at = minutes => epoch + minutes * 60;
  const snapshot = (id, kind, fields) => ({activity_id: id, kind, location_id: 'home', status: 'active',
    planned_duration_seconds: 600, elapsed_seconds: 0, ...fields});
  const watch = content_id => ({action: 'interact', app_id: 'bilibili', content_id});
  const cook = content_id => ({action: 'interact', app_id: null, content_id});
  const played = (content_id, app_id) => ({content_id, app_id, completed: true});
  const step = (id, kind, start, fields, extra = {}) => event('activity_progress', {activity: snapshot(id, kind,
    {started_at: at(start), ...fields}), ...extra}, {activity_id: id, occurred_at: extra.interval_end ?? at(start)});
  const accepted = (id, kind, start, fields) => event('action_accepted', {status: 'in_progress',
    activity: snapshot(id, kind, {started_at: at(start), ...fields})}, {activity_id: id, occurred_at: at(start)});
  const orders = [
    {order_id: 'order-noodles', goods_id: 'beef-noodles', app_id: 'meituan', total_price_fen: 2800,
      payment_app_id: 'alipay'},
    {order_id: 'order-tissue', goods_id: 'tissue', app_id: null, total_price_fen: 600, payment_app_id: null}];
  const lookup = {action: 'search', query: '食品咖啡', app_id: 'meituan'};
  const view = await viewer([
    // 用哔哩哔哩连播剧集：第一条进度事件就是第一集做到头的那一条，快照里的当前内容已经换成第二集。
    accepted('watch', 'interact', 0, {data: watch('c-drama-1')}),
    step('watch', 'interact', 0, {elapsed_seconds: 1800, data: watch('c-drama-2')},
      {interval_start: at(0), interval_end: at(30), content: played('c-drama-1', 'bilibili')}),
    step('watch', 'interact', 0, {status: 'cancelled', elapsed_seconds: 2700, data: watch('c-drama-2')},
      {interval_start: at(30), interval_end: at(45), content: played('c-drama-2', 'bilibili')}),
    // 在家做晚饭系列的两集。
    accepted('cook', 'interact', 60, {data: cook('c-dinner-1')}),
    step('cook', 'interact', 60, {elapsed_seconds: 1800, data: cook('c-dinner-2')},
      {interval_start: at(60), interval_end: at(90), content: played('c-dinner-1', null)}),
    step('cook', 'interact', 60, {status: 'completed', elapsed_seconds: 3300, data: cook('c-dinner-2')},
      {interval_start: at(90), interval_end: at(115), content: played('c-dinner-2', null)}),
    // 一次购买分成经美团下单和到店两张订单；出行与睡眠照原格式。
    accepted('buy', 'purchase', 120, {data: {action: 'purchase', order_ids: ['order-tissue', 'order-noodles']}}),
    event('action_result', {status: 'in_progress', data: {orders}}, {activity_id: 'buy', occurred_at: at(120)}),
    accepted('drive', 'travel', 130, {destination_id: 'office', travel_method_id: 'driving', data: {action: 'travel'}}),
    accepted('sleep', 'sleep', 150, {data: {action: 'sleep'}}),
    // 一次带 app 的搜索做完，一次没有 app 的搜索。
    accepted('look', 'search', 160, {data: lookup}),
    step('look', 'search', 160, {status: 'completed', elapsed_seconds: 420, data: lookup},
      {interval_start: at(160), interval_end: at(167)}),
    accepted('ask', 'search', 170, {data: {action: 'search', query: '纸巾', app_id: null}}),
  ]);
  t.after(() => view.close());
  const markup = view.activities();
  const phrases = ['使用哔哩哔哩《测试剧集第一集》《测试剧集第二集》', '在家：做晚饭《备菜做饭》《吃晚饭》',
    '购买牛肉面（经美团下单）；纸巾（到店）'];
  // 搜索写「搜索<query>（<app 名>）」，没有 app 的不写括号。
  const searches = ['搜索食品咖啡（美团）', '搜索纸巾'];
  // 活动类型列仍是种类标签（搜索是「搜索」），「目标」列是写法；泳道的标签同一句，出行、睡眠的泳道照原格式「种类 目标」。
  assert.deepEqual(tableRows(markup, 'act-table').map(cells => [cells[2].replace(/<[^>]*>/g, ''), cells[3]]), [
    ['互动', phrases[0]], ['互动', phrases[1]], ['购买', phrases[2]], ['出行', '驾车 · → 公司'], ['睡眠', '—'],
    ['搜索', searches[0]], ['搜索', searches[1]]]);
  assert.deepEqual(activityGroups(markup).map(lane => lane.label), [...phrases, '出行 驾车 · → 公司', '睡眠 —', ...searches]);
  // 搜索的类型标签用它自己的颜色。
  assert.ok(markup.includes('<span class="act-kind" style="background:#5b8def33;color:#5b8def">搜索</span>'));
  // 时间线：受理行和活动段行直接写写法；一集做到头的那条活动段行写的是刚做完的这一集。
  assert.equal(view.summary(1), `已受理 · 使用哔哩哔哩《测试剧集第一集》 · 计划 10分`);
  assert.equal(view.summary(2), '活动段 · 使用哔哩哔哩《测试剧集第一集》 · 进行中 · 已进行 30分');
  assert.equal(view.summary(3), '活动段 · 使用哔哩哔哩《测试剧集第二集》 · 已取消 · 已进行 45分');
  assert.equal(view.summary(4), '已受理 · 在家：做晚饭《备菜做饭》 · 计划 10分');
  assert.equal(view.summary(5), '活动段 · 在家：做晚饭《备菜做饭》 · 进行中 · 已进行 30分');
  assert.equal(view.summary(6), '活动段 · 在家：做晚饭《吃晚饭》 · 已完成 · 已进行 55分');
  assert.equal(view.summary(7), `已受理 · ${phrases[2]} · 计划 10分`);
  // 出行、睡眠行与改动之前逐字相同。
  assert.equal(view.summary(9), '已受理 · 出行 · 驾车 · → 公司 · 计划 10分');
  assert.equal(view.summary(10), '已受理 · 睡眠 · — · 计划 10分');
  assert.equal(view.summary(11), `已受理 · ${searches[0]} · 计划 10分`);
  assert.equal(view.summary(12), `活动段 · ${searches[0]} · 已完成 · 已进行 7分`);
  assert.equal(view.summary(13), `已受理 · ${searches[1]} · 计划 10分`);
  assert.deepEqual(view.errors, []);
});

test('a purchase order missing from the order records is named as missing at its own position', async t => {
  const at = minutes => epoch + minutes * 60;
  const accepted = (id, start, order_ids) => event('action_accepted', {status: 'in_progress',
    activity: {activity_id: id, kind: 'purchase', location_id: 'home', status: 'active', started_at: at(start),
      planned_duration_seconds: 600, elapsed_seconds: 0, data: {action: 'purchase', order_ids}}},
  {activity_id: id, occurred_at: at(start)});
  const orders = [
    {order_id: 'order-noodles', goods_id: 'beef-noodles', app_id: 'meituan', total_price_fen: 2800,
      payment_app_id: 'alipay'},
    {order_id: 'order-tissue', goods_id: 'tissue', app_id: null, total_price_fen: 600, payment_app_id: null}];
  const view = await viewer([
    event('action_result', {status: 'in_progress', data: {orders}}, {occurred_at: at(0)}),
    // 找不到的订单渠道不明：它在 order_ids 里排第几，就在第几段；找得到的各段仍照渠道的次序排。
    accepted('first', 0, ['order-gone', 'order-tissue', 'order-noodles']),
    accepted('middle', 10, ['order-tissue', 'order-lost', 'order-noodles']),
    accepted('last', 20, ['order-noodles', 'order-tissue', 'order-gone']),
  ]);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), [
    '购买名称缺失（order-gone）；牛肉面（经美团下单）；纸巾（到店）',
    '购买牛肉面（经美团下单）；名称缺失（order-lost）；纸巾（到店）',
    '购买牛肉面（经美团下单）；纸巾（到店）；名称缺失（order-gone）']);
  assert.equal(view.summary(2), '已受理 · 购买名称缺失（order-gone）；牛肉面（经美团下单）；纸巾（到店） · 计划 10分');
  // 同一个身份只写一次英文错误。
  assert.deepEqual(view.errors, ['order-gone', 'order-lost'].map(key => `Missing recorded object name: ${key}`));
});

test('result rows name the ordering channel and the payment app', async t => {
  const view = await viewer([event('action_result', {status: 'completed', message: 'Purchase completed', data: {
    orders: [
      {order_id: 'order-noodles', goods_id: 'beef-noodles', app_id: 'meituan', total_price_fen: 2800,
        payment_app_id: 'alipay'},
      {order_id: 'order-tissue', goods_id: 'tissue', app_id: null, total_price_fen: 600, payment_app_id: null},
      {order_id: 'order-notebook', goods_id: 'online-notebook', app_id: 'bilibili', total_price_fen: 1200,
        payment_app_id: 'bilibili'}]}})]);
  t.after(() => view.close());
  // 每条商品履约记录一段：商品、金额、渠道（经某 app 下单或到店），有支付 app 再写它的名称（直付时就是下单的 app）。
  assert.equal(view.summary(1), '结果 已完成 · Purchase completed · 订单 牛肉面 ¥28.00（经美团下单） · 支付 支付宝' +
    ' · 订单 纸巾 ¥6.00（到店） · 订单 平台笔记本 ¥12.00（经哔哩哔哩下单） · 支付 哔哩哔哩');
  assert.deepEqual(view.errors, []);
});

test('phone records name their app and what happened', async t => {
  const view = await viewer([
    ...CASES.phone.map(item => event('environment_event', item.data, {visibility: 'system'})),
    event('environment_event', {kind: 'app_foreground', app_id: 'meituan', step: 'waiting',
      interval_start: epoch, interval_end: epoch + 60}, {visibility: 'system'}),
  ]);
  t.after(() => view.close());
  // 三个步骤、三种订单通知标题与支付成功，app 名按事件的 app_id 取（含功能 app），与共用用例文件逐条相同。
  CASES.phone.forEach((item, index) => assert.equal(view.summary(index + 1), `世界事件 · ${item.text}`, item.name));
  // 查看器会打开别的版本的运行：三个之外的步骤照原值显示。
  assert.equal(view.summary(CASES.phone.length + 1), '世界事件 · app 前台 · 美团 · waiting');
  assert.deepEqual(view.errors, []);
});

/* ---------- 查看器里的连续使用：同一个 app 首尾相接的几次使用 ---------- */

/** @brief 2026 年 9 月某日（缺省 28 日）当地 clock 时刻的整数秒。 */
const at = (clock, day = '28') => Date.parse(`2026-09-${day}T${clock}+08:00`) / 1000;

/** @brief 一次 app 使用（appId 为 null 时是在地点做的事）：开始它的受理事件和一条进度事件，区间从 start 到 end，
 *  正文带这一段放过的内容。时刻都显式给出。 */
function appUse(id, appId, contentId, start, end, {agent = 1, status = 'completed'} = {}) {
  const snapshot = fields => ({activity_id: id, kind: 'interact', location_id: 'home', started_at: start,
    planned_duration_seconds: end - start, data: {action: 'interact', app_id: appId, content_id: contentId},
    ...fields});
  const content = {content_id: contentId, app_id: appId, completed: status === 'completed'};
  return [
    event('action_accepted', {status: 'in_progress', activity: snapshot({status: 'active', elapsed_seconds: 0})},
      {activity_id: id, agent_id: agent, occurred_at: start}),
    event('activity_progress', {activity: snapshot({status, elapsed_seconds: end - start}),
      interval_start: start, interval_end: end, content}, {activity_id: id, agent_id: agent, occurred_at: end}),
  ];
}

/** @brief 一次暂停过的 app 使用：受理事件与两条进度事件，两个区间之间是暂停，放的是同一条内容。 */
function pausedUse(id, appId, contentId, [start, pause], [resume, end]) {
  const [accepted] = appUse(id, appId, contentId, start, end);
  const progress = (from, to, status) => event('activity_progress', {activity: {...accepted.data.activity, status,
    elapsed_seconds: to - from}, interval_start: from, interval_end: to,
  content: {content_id: contentId, app_id: appId, completed: status === 'completed'}},
  {activity_id: id, agent_id: 1, occurred_at: to});
  return [accepted, progress(start, pause, 'paused'), progress(resume, end, 'completed')];
}

/** @brief 那一晚的十二次使用：活动身份、app、内容身份、起、止（起止读自 issue 13 那次运行的数据库）。 */
const NIGHT = [
  ['b1', 'bilibili', 'n-walk-gear', '19:52:00', '19:53:30'],
  ['b2', 'bilibili', 'n-rain-gear', '20:00:00', '20:02:30'],
  ['b3', 'bilibili', 'n-puzzle', '20:19:33', '20:22:03'],
  ['b4', 'bilibili', 'content-long-video-cooking-002', '20:22:03', '20:42:03'],
  ['b5', 'bilibili', 'n-family-photo', '20:42:03', '20:43:33'],
  ['m1', 'netease', 'n-evening-songs', '20:43:33', '21:23:33'],
  ['b6', 'bilibili', 'n-iced-americano', '21:23:33', '21:26:03'],
  ['b7', 'bilibili', 'n-desk-photo', '21:26:03', '21:28:03'],
  ['b8', 'bilibili', 'content-long-video-nature-009', '21:28:03', '21:58:03'],
  ['w1', 'wechat', 'n-reading-corner', '21:58:03', '21:59:33'],
  ['w2', 'wechat', 'n-packing-list', '21:59:33', '22:01:03'],
  ['b9', 'bilibili', 'n-helmet-check', '22:51:03', '22:52:33'],
];
/** @brief 那一晚的三个 app 和十二条内容经假运行目录里的冻结目录喂入；两条长内容和网易云音乐那一条的标题是自拟的。 */
const NIGHT_CATALOG = {
  apps: [{app_id: 'bilibili', name: '哔哩哔哩'}, {app_id: 'netease', name: '网易云音乐'}, {app_id: 'wechat', name: '微信'}],
  contents: Object.entries({'n-walk-gear': '散步装备准备', 'n-rain-gear': '雨天出门准备', 'n-puzzle': '拼图边框练习',
    'content-long-video-cooking-002': '回家做饭长视频', 'n-family-photo': '家庭合照挑选', 'n-evening-songs': '晚间歌单',
    'n-iced-americano': '冰美式制作小记', 'n-desk-photo': '桌面物品拍摄', 'content-long-video-nature-009': '自然风光长视频',
    'n-reading-corner': '亲子阅读角', 'n-packing-list': '旅行行李清单', 'n-helmet-check': '骑行头盔检查'})
    .map(([content_id, title]) => ({content_id, title})),
  goods: [], locations: [{location_id: 'home', name: '淀山湖大道东渡悦来城公寓'}],
};
/** @brief 那一晚的全部事件：每次使用一条受理事件、一条进度事件。 */
const nightEvents = () => NIGHT.flatMap(([id, app, content, start, end]) =>
  appUse(id, app, content, at(start), at(end)));
/** @brief 那一晚活动表各行的「连续使用」标记。 */
const NIGHT_MARKS = ['—', '—',
  ...[1, 2, 3].map(index => `09/28 20:19–09/28 20:43 · 第 ${index} 段，共 3 段`), '—',
  ...[1, 2, 3].map(index => `09/28 21:23–09/28 21:58 · 第 ${index} 段，共 3 段`),
  ...[1, 2].map(index => `09/28 21:58–09/28 22:01 · 第 ${index} 段，共 2 段`), '—'];
/** @brief 那一晚各次使用的受理行里「接续」写的时刻（按使用的次序，不是后续段的为空）。 */
const NIGHT_CONTINUES = [null, null, null, '09/28 20:19', '09/28 20:19', null, null, '09/28 21:23', '09/28 21:23',
  null, '09/28 21:58', null];

/** @brief 活动表各行的最后一格（「连续使用」标记栏）。 */
const marks = markup => tableRows(markup, 'act-table').map(cells => cells.at(-1));

/** @brief 全部受理行的摘要，按事件序号。 */
const acceptances = view => [...view.state.events].filter(entry => entry.type === 'action_accepted')
  .map(entry => entry.sum);

test('touching uses of one app are drawn as one lane block labelled with every item in order', async t => {
  const view = await viewer(nightEvents(), {catalog: NIGHT_CATALOG});
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  // 十二次使用合成七个可选对象、七个条块；名称把各段放过的内容依次列出，显示行另按并发复用。
  assert.deepEqual(drawn.map(lane => lane.label), [
    '使用哔哩哔哩《散步装备准备》', '使用哔哩哔哩《雨天出门准备》',
    '使用哔哩哔哩《拼图边框练习》《回家做饭长视频》《家庭合照挑选》', '使用网易云音乐《晚间歌单》',
    '使用哔哩哔哩《冰美式制作小记》《桌面物品拍摄》《自然风光长视频》', '使用微信《亲子阅读角》《旅行行李清单》',
    '使用哔哩哔哩《骑行头盔检查》']);
  assert.deepEqual(drawn.map(lane => lane.bars.length), [1, 1, 1, 1, 1, 1, 1]);
  const t0 = at('00:00:00'), span = 86400;
  const [puzzle] = drawn[2].bars;
  assert.equal(puzzle.left, String((at('20:19:33') - t0) / span * 100));
  assert.equal(puzzle.width, String((at('20:43:33') - at('20:19:33')) / span * 100));
  assert.equal(puzzle.title, '2026/09/28 20:19:33–2026/09/28 20:43:33 · ' +
    '使用哔哩哔哩《拼图边框练习》《回家做饭长视频》《家庭合照挑选》 · 连续使用，共 3 段');
  assert.equal(drawn[4].bars[0].title, '2026/09/28 21:23:33–2026/09/28 21:58:03 · ' +
    '使用哔哩哔哩《冰美式制作小记》《桌面物品拍摄》《自然风光长视频》 · 连续使用，共 3 段');
  assert.equal(drawn[5].bars[0].title, '2026/09/28 21:58:03–2026/09/28 22:01:03 · ' +
    '使用微信《亲子阅读角》《旅行行李清单》 · 连续使用，共 2 段');
  assert.ok(markup.includes('同一时间轴上的条块表示实际执行区间；空白表示尚无结算记录。' +
    '首尾相接的同一 app 使用合成条块；先后执行的区间复用显示行，只有实际重叠时分行。'));
  assert.deepEqual(view.errors, []);
});

test('a gap, an overlap or a different app ends a continuous use', async t => {
  const view = await viewer(nightEvents(), {catalog: NIGHT_CATALOG});
  t.after(() => view.close());
  const drawn = activityGroups(view.activities());
  // 19:52:00 和 20:00:00 两次隔了 390 秒，各自保留条块，名称和悬停文字里没有「连续使用」。
  assert.deepEqual(drawn.slice(0, 2).map(lane => lane.bars[0].title), [
    '2026/09/28 19:52:00–2026/09/28 19:53:30 · 使用哔哩哔哩《散步装备准备》',
    '2026/09/28 20:00:00–2026/09/28 20:02:30 · 使用哔哩哔哩《雨天出门准备》']);
  // 哔哩哔哩 20:43:33 结束、网易云音乐同一秒开始：两个 app 各自保留条块；21:23:33 和 21:58:03 两处同理。
  assert.equal(drawn[3].bars[0].title, '2026/09/28 20:43:33–2026/09/28 21:23:33 · 使用网易云音乐《晚间歌单》');
  assert.ok(drawn[2].bars[0].title.startsWith('2026/09/28 20:19:33–2026/09/28 20:43:33 · '));
  assert.ok(drawn[4].bars[0].title.startsWith('2026/09/28 21:23:33–2026/09/28 21:58:03 · '));
  assert.ok(drawn[5].bars[0].title.startsWith('2026/09/28 21:58:03–2026/09/28 22:01:03 · '));
  // 同一个 app 相隔恰好 1 秒的两次、区间重叠 1 秒的两次：都是两个可选对象、两个条块，标记栏都是「—」。
  const apart = await viewer([
    ...appUse('gap-1', 'douyin', 'c-short', at('10:00:00'), at('10:02:00')),
    ...appUse('gap-2', 'douyin', 'c-short-2', at('10:02:01'), at('10:03:31')),
    ...appUse('overlap-1', 'douyin', 'c-short', at('12:00:00'), at('12:02:00')),
    ...appUse('overlap-2', 'douyin', 'c-short-2', at('12:01:59'), at('12:03:29')),
  ]);
  t.after(() => apart.close());
  const markup = apart.activities();
  assert.deepEqual(activityGroups(markup).map(lane => lane.bars.length), [1, 1, 1, 1]);
  assert.ok(activityGroups(markup).every(lane => !lane.bars[0].title.includes('连续使用')));
  assert.deepEqual(marks(markup), ['—', '—', '—', '—']);
  assert.ok(!acceptances(apart).some(text => text.includes('接续')));
  assert.deepEqual(apart.errors, []);
});

test('only app uses of one person join, never location activities, purchases, queries, phone foreground records or other people', async t => {
  const snapshot = (id, kind, start, end, data) => ({activity_id: id, kind, location_id: 'home', status: 'active',
    started_at: start, planned_duration_seconds: end - start, elapsed_seconds: 0, data});
  /** 一项手写的活动：受理事件与一条区间为正的进度事件。 */
  const handWritten = (id, kind, start, end, data) => [
    event('action_accepted', {status: 'in_progress', activity: snapshot(id, kind, start, end, data)},
      {activity_id: id, occurred_at: start}),
    event('activity_progress', {activity: {...snapshot(id, kind, start, end, data), status: 'completed'},
      interval_start: start, interval_end: end}, {activity_id: id, occurred_at: end})];
  const notebook = {order_id: 'order-notebook', goods_id: 'online-notebook', app_id: 'bilibili', total_price_fen: 1200,
    payment_app_id: 'bilibili'};
  const view = await viewer([
    // 同一秒相接的两项在地点做的事。
    ...appUse('rest', null, 'c-rest', at('19:00:00'), at('19:15:00')),
    ...appUse('chat', null, 'c-chat', at('19:15:00'), at('19:25:00')),
    // 一次哔哩哔哩使用后紧接一次经哔哩哔哩下单的购买。
    ...appUse('watch-1', 'bilibili', 'c-article', at('20:00:00'), at('20:01:00')),
    ...handWritten('buy', 'purchase', at('20:01:00'), at('20:02:00'),
      {action: 'purchase', order_ids: ['order-notebook']}),
    event('action_result', {status: 'completed', data: {orders: [notebook]}}, {occurred_at: at('20:02:00')}),
    // 一项种类为 search、带同一个 app_id 的活动，同一秒接着一次哔哩哔哩使用。
    ...handWritten('look', 'search', at('20:02:00'), at('20:03:00'), {action: 'search',
      query: '笔记本', app_id: 'bilibili'}),
    ...appUse('watch-2', 'bilibili', 'c-image', at('20:03:00'), at('20:04:00')),
    // 一条同一 app 的 app 前台世界事件把两次使用之间的空档补满。
    event('environment_event', {kind: 'app_foreground', app_id: 'bilibili', step: 'ordering',
      interval_start: at('20:04:00'), interval_end: at('20:05:00')},
      {occurred_at: at('20:05:00'), visibility: 'system'}),
    ...appUse('watch-3', 'bilibili', 'c-course', at('20:05:00'), at('20:06:00')),
    // 另一个人物在同一秒接着用同一个 app。
    ...appUse('other-person', 'bilibili', 'c-long', at('20:06:00'), at('20:07:00'), {agent: 2}),
  ]);
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  assert.equal(drawn.length, view.state.acts.length);
  assert.equal(drawn.length, 8);
  assert.ok(drawn.every(lane => lane.bars.every(bar => !bar.title.includes('连续使用'))));
  assert.deepEqual(marks(markup), Array(8).fill('—'));
  assert.ok(!view.state.events.some(entry => entry.sum.includes('接续')));
});

test('the activity table keeps one row per activity and marks its place in the continuous use', async t => {
  const view = await viewer(nightEvents(), {catalog: NIGHT_CATALOG});
  t.after(() => view.close());
  const markup = view.activities();
  const rows = tableRows(markup, 'act-table');
  assert.equal(rows.length, 12);
  // 当天时间列与完整连续使用标记明确区分，标记不能点、不带排序属性。
  assert.ok(markup.includes('<th>目标</th><th>当天结束</th><th class="num">当天已结算</th>' +
    '<th>连续使用（完整记录）</th></tr></thead>'));
  assert.deepEqual(rows.map(cells => cells.at(-1)), NIGHT_MARKS);
  // 第四格仍是每次使用自己的写法。
  assert.deepEqual(rows.map(cells => cells[3]), NIGHT.map(([, app, content]) =>
    `使用${NIGHT_CATALOG.apps.find(row => row.app_id === app).name}` +
    `《${NIGHT_CATALOG.contents.find(row => row.content_id === content).title}》`));
  assert.ok(markup.includes('当天共 12 项活动 · 点击表头排序'));
  assert.ok(view.overview().includes('<span class="k">接受</span><span class="v" style="color:var(--ok)">12</span>'));
});

test('the acceptance of a later use names the continuous use it continues', async t => {
  const events = nightEvents();
  // 给 20:22:03 那次再加一条序号更大、带着同一项活动的受理事件（重放时带 reused 的那一种）。
  const reused = {...events[6], data: {...events[6].data, reused: true}, occurred_at: at('22:53:00')};
  const view = await viewer([...events, reused], {catalog: NIGHT_CATALOG});
  t.after(() => view.close());
  const texts = acceptances(view);
  NIGHT_CONTINUES.forEach((start, index) => {
    if (start) assert.ok(texts[index].endsWith(` · 接续 ${start} 起的连续使用`), texts[index]);
    else assert.ok(!texts[index].includes('接续'), texts[index]);
  });
  assert.equal(texts[2], '已受理 · 使用哔哩哔哩《拼图边框练习》 · 计划 2分');
  assert.equal(texts[4], '已受理 · 使用哔哩哔哩《家庭合照挑选》 · 计划 1分 · 接续 09/28 20:19 起的连续使用');
  assert.equal(texts[5], '已受理 · 使用网易云音乐《晚间歌单》 · 计划 40分');
  assert.equal(texts[10], '已受理 · 使用微信《旅行行李清单》 · 计划 1分 · 接续 09/28 21:58 起的连续使用');
  // 后加的那条受理事件不加半句；全部活动段行都没有这半句。
  assert.equal(texts[12], '已受理 · 使用哔哩哔哩《回家做饭长视频》 · 计划 20分');
  assert.ok(view.state.events.filter(entry => entry.type === 'activity_progress')
    .every(entry => !entry.sum.includes('接续')));
  // 在时间线里搜「连续使用」能找出全部后续各段的受理行。
  assert.equal(view.state.events.filter(entry => entry.sum.includes('连续使用')).length, 5);
});

test('a paused and resumed use keeps its own row and two blocks', async t => {
  const view = await viewer(pausedUse('long', 'bilibili', 'c-long', [at('21:00:00'), at('21:08:00')],
    [at('21:30:00'), at('21:50:00')]));
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  assert.deepEqual(drawn.map(lane => lane.label), ['使用哔哩哔哩《测试长视频》']);
  assert.deepEqual(drawn[0].bars.map(bar => bar.title), [
    '2026/09/28 21:00:00–2026/09/28 21:08:00 · 使用哔哩哔哩《测试长视频》',
    '2026/09/28 21:30:00–2026/09/28 21:50:00 · 使用哔哩哔哩《测试长视频》']);
  assert.deepEqual(marks(markup), ['—']);
  assert.deepEqual(view.errors, []);
});

test('a use of the same app that fills a pause joins both halves', async t => {
  /** 21:00 打开哔哩哔哩，21:08 暂停；同一秒再打开哔哩哔哩，21:10:30 放完；resume 时恢复先开的那次，21:22:30 放完。 */
  const fill = resume => {
    const [accepted, before, after] = pausedUse('first', 'bilibili', 'c-long', [at('21:00:00'), at('21:08:00')],
      [resume, at('21:22:30')]);
    return [accepted, before, ...appUse('second', 'bilibili', 'c-image', at('21:08:00'), at('21:10:30')), after];
  };
  const view = await viewer(fill(at('21:10:30')));
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  assert.equal(drawn.length, 1);
  assert.equal(drawn[0].label, '使用哔哩哔哩《测试长视频》《测试图文》《测试长视频》');
  assert.deepEqual(drawn[0].bars.map(bar => bar.title), ['2026/09/28 21:00:00–2026/09/28 21:22:30 · ' +
    '使用哔哩哔哩《测试长视频》《测试图文》《测试长视频》 · 连续使用，共 3 段']);
  assert.deepEqual(marks(markup), ['09/28 21:00–09/28 21:22 · 第 1、3 段，共 3 段',
    '09/28 21:00–09/28 21:22 · 第 2 段，共 3 段']);
  const texts = acceptances(view);
  assert.ok(!texts[0].includes('接续'));
  assert.ok(texts[1].endsWith(' · 接续 09/28 21:00 起的连续使用'));
  // 恢复晚了一秒：先开那次的前半段和后开的那次连成 2 段，后半段自成一条；两项活动仍画在同一行，行里两个条块。
  const late = await viewer(fill(at('21:10:31')));
  t.after(() => late.close());
  const lateMarkup = late.activities();
  const lateLanes = activityGroups(lateMarkup);
  assert.equal(lateLanes.length, 1);
  assert.deepEqual(lateLanes[0].bars.map(bar => bar.title), [
    '2026/09/28 21:00:00–2026/09/28 21:10:30 · 使用哔哩哔哩《测试长视频》《测试图文》 · 连续使用，共 2 段',
    '2026/09/28 21:10:31–2026/09/28 21:22:30 · 使用哔哩哔哩《测试长视频》']);
  assert.deepEqual(marks(lateMarkup), ['09/28 21:00–09/28 21:10 · 第 1 段，共 2 段',
    '09/28 21:00–09/28 21:10 · 第 2 段，共 2 段']);
});

test('a paused use that touches another use on each side is marked with both continuous uses', async t => {
  const [accepted, before, after] = pausedUse('first', 'bilibili', 'c-long', [at('21:00:00'), at('21:08:00')],
    [at('21:38:00'), at('21:50:00')]);
  const view = await viewer([accepted, before,
    ...appUse('middle', 'bilibili', 'c-image', at('21:08:00'), at('21:10:30')),
    ...appUse('later', 'bilibili', 'c-article', at('21:30:00'), at('21:38:00')), after]);
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  assert.equal(drawn.length, 1);
  assert.deepEqual(drawn[0].bars.map(bar => bar.title), [
    '2026/09/28 21:00:00–2026/09/28 21:10:30 · 使用哔哩哔哩《测试长视频》《测试图文》 · 连续使用，共 2 段',
    '2026/09/28 21:30:00–2026/09/28 21:50:00 · 使用哔哩哔哩《测试文章》《测试长视频》 · 连续使用，共 2 段']);
  assert.deepEqual(marks(markup), [
    '09/28 21:00–09/28 21:10 · 第 1 段，共 2 段；09/28 21:30–09/28 21:50 · 第 2 段，共 2 段',
    '09/28 21:00–09/28 21:10 · 第 2 段，共 2 段', '09/28 21:30–09/28 21:50 · 第 1 段，共 2 段']);
  assert.deepEqual(acceptances(view).map(text => text.includes('接续')), [false, true, false]);
});

test('midnight, time zone, paging, sorting and timeline filters never cut a continuous use', async t => {
  const events = [
    ...appUse('before', 'bilibili', 'c-article', at('23:58:00'), at('00:00:30', '29')),
    ...appUse('after', 'bilibili', 'c-image', at('00:00:30', '29'), at('00:03:00', '29')),
    event('observation', {}, {occurred_at: at('01:00:00', '29')}),
  ];
  const view = await viewer(events);
  t.after(() => view.close());
  const pair = [1, 2].map(index => `09/28 23:58–09/29 00:03 · 第 ${index} 段，共 2 段`);
  const markup = view.activities();
  assert.deepEqual(activityGroups(markup).map(lane => lane.bars.length), [1]);
  assert.deepEqual(marks(markup), [pair[0]]);
  // 换到次日：两项活动均有当天执行，完整连续使用的标记仍包含前一天。
  view.get('#calendar-date').onchange({target:{value:'2026-09-29'}});
  assert.deepEqual(marks(view.get('#act-body').innerHTML),pair);
  // 每页一行：两页各一行，标记不变。
  view.run('AT.pageSize = 1');
  assert.deepEqual(marks(view.activities()), [pair[0]]);
  view.get('#at-next').onclick();
  assert.deepEqual(marks(view.get('#act-body').innerHTML), [pair[1]]);
  // 按活动类型倒序排：标记跟着各自的行。
  view.run("AT.pageSize = 50; AT.page = 0; AT.sortKey = 'kind'; AT.sortDir = -1");
  const sorted = tableRows(view.activities(), 'act-table');
  assert.deepEqual(sorted.map(cells => [cells[3], cells.at(-1)]), [
    ['使用哔哩哔哩《测试图文》', pair[1]], ['使用哔哩哔哩《测试文章》', pair[0]]]);
  // 时间线的起点设到零点：筛出的后一次受理行仍写整条连续使用的起点。
  view.run('renderTimeline()');
  view.get('#tl-r0').oninput({target: {value: String(at('00:00:00', '29'))}});
  const shown = [...view.run('TL.filtered.map(entry => entry.sum)')];
  assert.deepEqual(shown.filter(text => text.startsWith('已受理')),
    ['已受理 · 使用哔哩哔哩《测试图文》 · 计划 2分 · 接续 09/28 23:58 起的连续使用']);
  // 导出清单的时区换成东京：标记和半句里的时刻都晚一小时。
  const tokyo = await viewer(events, {timezone: 'Asia/Tokyo'});
  t.after(() => tokyo.close());
  assert.deepEqual(marks(tokyo.activities()),
    [1, 2].map(index => `09/29 00:58–09/29 01:03 · 第 ${index} 段，共 2 段`));
  assert.ok(acceptances(tokyo)[1].endsWith(' · 接续 09/29 00:58 起的连续使用'));
});

test('a use cut by the run end keeps the uses that touch it', async t => {
  const done = appUse('done', 'bilibili', 'c-article', at('20:00:00'), at('20:01:00'));
  const [accepted, progress] = appUse('cut', 'bilibili', 'c-long', at('20:01:00'), at('20:01:30'), {status: 'active'});
  // 后一次只有一条进度事件、状态仍是进行中：连成一条，终点是最后一次结算的时刻。
  const view = await viewer([...done, accepted, progress]);
  t.after(() => view.close());
  const markup = view.activities();
  assert.deepEqual(activityGroups(markup).map(lane => lane.bars.map(bar => bar.title)), [[
    '2026/09/28 20:00:00–2026/09/28 20:01:30 · 使用哔哩哔哩《测试文章》《测试长视频》 · 连续使用，共 2 段']]);
  assert.deepEqual(marks(markup), [1, 2].map(index => `09/28 20:00–09/28 20:01 · 第 ${index} 段，共 2 段`));
  // 后一次受理之后没有任何进度事件：它没有执行段，前一次标记栏是「—」，后一次受理行不加半句。
  const pending = await viewer([...done, accepted]);
  t.after(() => pending.close());
  assert.deepEqual(marks(pending.activities()), ['—', '—']);
  assert.ok(!acceptances(pending)[1].includes('接续'));
});

test('an item continued in the next use is written once in the label of the continuous use', async t => {
  const view = await viewer([
    // 看到一半被结束，同一秒再打开接着放同一条内容，放完后同一秒又打开看另一条。
    ...appUse('first', 'bilibili', 'c-long', at('20:00:00'), at('20:20:00'), {status: 'cancelled'}),
    ...appUse('again', 'bilibili', 'c-long', at('20:20:00'), at('20:40:00')),
    ...appUse('other', 'bilibili', 'c-image', at('20:40:00'), at('20:45:00')),
  ]);
  t.after(() => view.close());
  const drawn = activityGroups(view.activities());
  assert.equal(drawn[0].label, '使用哔哩哔哩《测试长视频》《测试图文》');
  assert.deepEqual(drawn[0].bars.map(bar => bar.title), ['2026/09/28 20:00:00–2026/09/28 20:45:00 · ' +
    '使用哔哩哔哩《测试长视频》《测试图文》 · 连续使用，共 3 段']);
  assert.deepEqual(drawn.map(lane => lane.bars.length), [1]);
});

test('continuous uses are found without the frozen catalog', async t => {
  const view = await viewer(nightEvents(), {files: []});
  t.after(() => view.close());
  const markup = view.activities();
  const drawn = activityGroups(markup);
  // 条块、标记和「接续」只用身份和时刻，照样算出；标签里的名称显示缺失。
  assert.deepEqual(drawn.map(lane => lane.bars.length), [1, 1, 1, 1, 1, 1, 1]);
  assert.deepEqual(marks(markup), NIGHT_MARKS);
  NIGHT_CONTINUES.forEach((start, index) => assert.equal(acceptances(view)[index].includes('接续'), Boolean(start)));
  assert.equal(drawn[2].label, '使用名称缺失（bilibili）《名称缺失（n-puzzle）》' +
    '《名称缺失（content-long-video-cooking-002）》《名称缺失（n-family-photo）》');
  const missing = view.errors.filter(error => error.startsWith('Missing recorded object name: '));
  const identities = [...new Set(NIGHT.flatMap(([, app, content]) => [app, content]))];
  assert.deepEqual([...missing].sort(), identities.map(identity => `Missing recorded object name: ${identity}`).sort());
  assert.deepEqual(view.errors.filter(error => !missing.includes(error)),
    CATALOG_FILES.map(asset => `Frozen catalog file is missing: ${asset}`));
});

/** @brief 一次接连放几条的 app 使用：受理事件（当前内容是第一条）与每条一段首尾相接的进度事件，进度事件的快照换成
 *  接着放的那一条，最后一段的快照状态是 status。items 每项是 [内容身份, 起, 止, 这一段是否把这条放完]。 */
function feedUse(id, appId, items, status) {
  const start = items[0][1];
  const snapshot = (contentId, fields) => ({activity_id: id, kind: 'interact', location_id: 'home', started_at: start,
    planned_duration_seconds: items[0][2] - start, data: {action: 'interact', app_id: appId, content_id: contentId},
    ...fields});
  return [
    event('action_accepted', {status: 'in_progress', activity: snapshot(items[0][0],
      {status: 'active', elapsed_seconds: 0})}, {activity_id: id, agent_id: 1, occurred_at: start}),
    ...items.map(([contentId, from, to, completed], index) => event('activity_progress', {
      activity: snapshot((items[index + 1] ?? items[index])[0],
        {status: index === items.length - 1 ? status : 'active', elapsed_seconds: to - start}),
      interval_start: from, interval_end: to, content: {content_id: contentId, app_id: appId, completed}},
    {activity_id: id, agent_id: 1, occurred_at: to})),
  ];
}

test('a feed of more than three items is written with three titles and the count in the activity table, its lane and a joined lane', async t => {
  // 20:00 打开抖音接连放了四条，第四条放到一半被收尾；同一秒再打开抖音接着放那一条，放完停下。
  const view = await viewer([
    ...feedUse('feed', 'douyin', [['c-short', at('20:00:00'), at('20:02:00'), true],
      ['c-short-2', at('20:02:00'), at('20:03:30'), true], ['c-live', at('20:03:30'), at('20:28:30'), true],
      ['c-long', at('20:28:30'), at('20:30:00'), false]], 'cancelled'),
    ...appUse('again', 'douyin', 'c-long', at('20:30:00'), at('21:08:30')),
  ]);
  t.after(() => view.close());
  const markup = view.activities();
  const feed = '使用抖音《测试短视频》《测试短视频二》《测试实况》等 4 条';
  assert.deepEqual(targets(markup), [feed, '使用抖音《测试长视频》']);
  // 两项并成一行：c-long 在两项之间相邻，只算一次，标签与唯一的条块都写前三条加「等 4 条」。
  assert.deepEqual(activityGroups(markup).map(lane => lane.label), [feed]);
  assert.deepEqual(activityGroups(markup)[0].bars.map(bar => bar.title),
    [`2026/09/28 20:00:00–2026/09/28 21:08:30 · ${feed} · 连续使用，共 2 段`]);
  assert.deepEqual(view.errors, []);
});

/* ---------- 导出目录的加载与全文读取 ---------- */

/** @brief 把页面的 S.eventsFile 换成同样字节、但起点为 offset 的那一段要等 held 兑现才读完的文件。 */
function heldAt(view, offset, held) {
  const file = view.state.eventsFile;
  view.state.eventsFile = {name: file.name, size: file.size, slice(start, end) {
    const part = file.slice(start, end);
    if (start !== offset) return part;
    return {arrayBuffer: part.arrayBuffer, text: async () => { await held; return part.text(); }};
  }};
}

test('timeline detail reads the full line by byte range, and a failed read is shown and logged', async t => {
  const view = await viewer([event('observation', {balance_fen: 1000}), event('environment_event', {kind: 'weather'}),
    event('memory_updated', {operation: 'append_episodes', episodes: []})]);
  t.after(() => view.close());
  // 第一次展开先插入「读取中 …」，读完换成这一行的缩进 JSON。
  view.run('var detailRow = document.createElement("div")');
  const reading = view.run('toggleDetail(detailRow, 1)');
  assert.equal(view.run('detailRow.nextElementSibling.children[0].textContent'), '读取中 …');
  await reading;
  assert.equal(view.run('detailRow.nextElementSibling.children[0].textContent'),
    JSON.stringify(JSON.parse(view.exported.lines[0]), null, 2));
  await assert.rejects(view.run('fetchBody(999)'), {message: 'Event 999 is not in the loaded export'});
  // 文件被移走：详情里写读取失败，并写英文错误日志。
  view.state.eventsFile = {size: 1, slice: () => ({text: async () => { throw new Error('file moved'); }})};
  view.run('var movedRow = document.createElement("div")');
  await view.run('toggleDetail(movedRow, 2)');
  assert.equal(view.run('movedRow.nextElementSibling.children[0].textContent'), '读取失败：file moved');
  assert.ok(view.errors.includes('Event body could not be read: 2 file moved'), view.errors.join('\n'));
  // 读出的不是 JSON：照原文显示，写英文错误日志。
  view.state.eventsFile = {size: 8, slice: () => ({text: async () => 'not json'})};
  view.run('var textRow = document.createElement("div")');
  await view.run('toggleDetail(textRow, 3)');
  assert.equal(view.run('textRow.nextElementSibling.children[0].textContent'), 'not json');
  assert.ok(view.errors.some(error => error.startsWith('Event body is not JSON: 3 ')), view.errors.join('\n'));
});

test('a body read that finishes after a reload stays out of the next export\'s cache', async t => {
  const view = await viewer([event('observation', {balance_fen: 1}), event('observation', {balance_fen: 2})]);
  t.after(() => view.close());
  const first = view.exported.lines[0];
  let release;
  heldAt(view, 0, new Promise(resolve => { release = resolve; }));
  const pending = view.run('fetchBody(1)');
  await view.reload([event('environment_event', {kind: 'weather'})]);
  release();
  assert.equal(await pending, first);
  assert.equal(view.state.bodyCache.has(1), false);
  const next = view.exported.lines[0];
  assert.notEqual(next, first);
  assert.equal(await view.run('fetchBody(1)'), next);
});

test('a context render overtaken by a newer one does not overwrite it', async t => {
  const view = await viewer([contextEvent('one', contextRequest()), contextEvent('two', contextRequest(), 2)]);
  t.after(() => view.close());
  let release;
  heldAt(view, view.run("q('SELECT offset FROM event_lines WHERE event_seq=1')[0].offset"),
    new Promise(resolve => { release = resolve; }));
  const slow = view.run('ContextView.select(1)');
  await view.run('ContextView.select(2)');
  release();
  await slow;
  assert.ok(view.get('#ctx-body').innerHTML.includes('value="2" selected'));
  assert.ok(!view.get('#ctx-body').innerHTML.includes('value="1" selected'));
  assert.deepEqual(view.errors, []);
});

test('reloading an export without a final checkpoint keeps no person names from the previous run', async t => {
  const view = await viewer([event('observation', {})]);
  t.after(() => view.close());
  assert.ok(view.overview().includes('<span class="k">Agent</span><span class="v">陈曦</span>'));
  await view.reload([event('observation', {})], {checkpoint: false});
  const overview = view.overview();
  assert.ok(overview.includes('<span class="k">Agent</span><span class="v">agent 1</span>'), overview);
  assert.ok(!overview.includes('陈曦'));
});

test('the events file is the one beside the export manifest', async t => {
  const rows = [event('observation', {}), event('observation', {}, {occurred_at: epoch + 60})];
  const view = await viewer(rows);
  t.after(() => view.close());
  const decoy = directoryHandle('other', [fileHandle('events.jsonl', eventsFile('{"x":1}\n'))]);
  const exported = exportRun(rows, {});
  for (const directories of [[decoy, ...exported.directories], [...exported.directories, decoy]]) {
    await view.run('openExport')([], directories, () => {});
    assert.equal(view.state.fileName, 'export/events.jsonl');
    assert.equal(view.state.events.length, rows.length);
  }
});

test('the drop zone refuses a second drop while an export loads and shows a failed load', async t => {
  const rows = [event('observation', {})];
  const view = await viewer(rows);
  t.after(() => view.close());
  const refusal = 'Another export is still loading; drop again after it finishes';
  view.state.loading = true;
  await view.run('handleFiles')([], null);
  assert.equal(view.get('#drop-err').textContent, refusal);
  assert.ok(view.errors.includes(`Run viewer load refused: ${refusal}`));
  assert.equal(view.state.loading, true, 'the refused drop leaves the running load alone');
  // 只拖了数据库：回到拖放区并显示原因，空的主界面不留在原因之上。
  view.state.loading = false;
  view.get('#app').classList.add('on');
  view.get('#drop-zone').classList.add('hidden');
  await view.run('handleFiles')([droppedFile('footprints.sqlite', '')], null);
  const bare = 'footprints.sqlite is not opened directly: export the run with "worldmock export --run-dir ' +
    '<run directory> --output <new directory>" (--cutoff <event_seq> exports part of it) and drop the export directory';
  assert.equal(view.get('#drop-err').textContent, `加载失败：${bare}`);
  assert.ok(view.errors.includes(`Run viewer load failed: ${bare}`));
  assert.equal(view.get('#app').classList.contains('on'), false);
  assert.equal(view.get('#drop-zone').classList.contains('hidden'), false);
  assert.equal(view.state.loading, false);
  // 导出清单的时区 Intl 不认识：索引建好之后在读事件索引时失败，handleFiles 关掉已建的索引。
  let unknownZone = null;
  try {
    new Intl.DateTimeFormat('zh-CN', {timeZone: 'Mars/Olympus'});
  } catch (error) {
    unknownZone = error.message;
  }
  assert.ok(unknownZone);
  const live = new Set(Database.live);
  await view.run('handleFiles')(exportRun(rows, {files: [], timezone: 'Mars/Olympus'}).files, null);
  assert.equal(view.get('#drop-err').textContent, `加载失败：${unknownZone}`);
  assert.equal(view.state.db, null);
  assert.ok([...Database.live].every(database => live.has(database)), 'the half-built index is closed');
  assert.equal(view.state.loading, false);
});
