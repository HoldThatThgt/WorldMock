'use strict';

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const {CASES, ROOT, epoch, viewer, event, droppedFile, frozenCatalog, runManifest, targets} =
  require('./run_viewer_harness.cjs');

/** @brief 在独立上下文执行并列脚本 run-viewer-wording.js，同时收集它写的英文错误。 */
function wording() {
  const errors = [];
  const context = vm.createContext({console: {error: (...args) => errors.push(args.map(String).join(' '))}});
  vm.runInContext(readFileSync(path.join(ROOT, 'tools/run-viewer-wording.js'), 'utf8'), context,
    {filename: 'run-viewer-wording.js'});
  return {api: vm.runInContext('ViewerWording', context), errors};
}

/** @brief 名称表写成用例文件 names 一组的形状。 */
function plain(names) {
  const entries = map => Object.fromEntries(map);
  return {apps: entries(names.apps), goods: entries(names.goods), locations: entries(names.locations),
    travel_methods: entries(names.travel_methods),
    contents: Object.fromEntries([...names.contents].map(([key, {title, unit}]) => [key, {title, unit}]))};
}

/** @brief 按运行清单读用例文件 catalog 冻结的目录文件：素材按摘要取用，与页面传入的同一种「取得 File」函数。 */
async function loadCaseCatalog(api, catalog = CASES.catalog) {
  const assets = new Map(frozenCatalog(catalog).files.map(
    file => [file.name, async () => droppedFile(file.name, file.text)]));
  return api.loadCatalog(runManifest({}, undefined, catalog), assets);
}

test('shared cases give the same names and wording as the Python implementation', async () => {
  const {api, errors} = wording();
  assert.deepEqual(plain(api.namesFrom(CASES.catalog)), CASES.names);
  assert.deepEqual([...await loadCaseCatalog(api)], []);
  for (const item of CASES.activities) {
    const orders = new Map(Object.entries(item.orders));
    assert.equal(api.activityPhrase(item.snapshot, item.content_ids, orders), item.text, item.name);
  }
  for (const item of CASES.phone) assert.equal(api.phonePhrase(item.data), item.text, item.name);
  assert.deepEqual(errors, []);
  // 目录里没有的身份：Python 一侧是带种类与身份的故障，查看器显示「名称缺失（身份）」并恰好写一次英文错误。
  for (const item of CASES.missing) {
    const before = errors.length;
    const orders = new Map(Object.entries(item.orders));
    assert.equal(api.activityPhrase(item.snapshot, item.content_ids, orders), item.viewer_text, item.name);
    assert.deepEqual(errors.slice(before), [`Missing recorded object name: ${item.identity}`], item.name);
  }
});

test('the events of one activity written into SQLite give the activity table target the same wording', async t => {
  // 每组事件照原样写进测试用的 SQLite（信封带活动身份），经页面的加载入口取各条事件指向的内容后读活动表的「目标」。
  const rows = CASES.events.flatMap(item => item.events.map(entry =>
    event(entry.type, entry.data, {activity_id: entry.data.activity.activity_id})));
  const view = await viewer(rows);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), CASES.events.map(item => item.text));
  assert.deepEqual(view.errors, []);
});

test('app use without content has no wording', async t => {
  // 带 app 而内容身份为空的互动经页面的加载入口：空的内容身份与别的身份一样去查名称，活动表、总览条块、受理行和活动段行都写
  // 「名称缺失（null）」，英文错误恰好一次；不写成只有 app 名的「使用美团」。
  const activity = (status, elapsed) => ({activity_id: 'bare', agent_id: 1, kind: 'interact', location_id: 'home',
    status, planned_duration_seconds: 600, elapsed_seconds: elapsed,
    data: {action: 'interact', app_id: 'meituan', content_id: null}});
  const view = await viewer([
    event('action_accepted', {status: 'in_progress', activity: activity('active', 0)}, {activity_id: 'bare'}),
    event('activity_progress', {interval_start: epoch, interval_end: epoch + 60, activity: activity('completed', 60)},
      {activity_id: 'bare', occurred_at: epoch + 60}),
  ]);
  t.after(() => view.close());
  const phrase = '使用美团《名称缺失（null）》';
  const markup = view.activities();
  assert.deepEqual(targets(markup), [phrase]);
  assert.deepEqual([...markup.matchAll(/<button class="act-lane-bar"[^>]*>([^<]*)<\/button>/g)]
    .map(match => match[1]), [phrase]);
  assert.equal(view.summary(1), `已受理 · ${phrase} · 计划 10分`);
  assert.equal(view.summary(2), `活动段 · ${phrase} · 已完成 · 已进行 1分`);
  assert.deepEqual(view.errors, ['Missing recorded object name: null']);
});

test('search wording includes query and optional app_id and rejects missing app', async t => {
  const {api, errors} = wording();
  assert.deepEqual([...await loadCaseCatalog(api)], []);
  const unscoped = {kind: 'search', location_id: 'home', data: {action: 'search', query: '咖啡', app_id: null}};
  const scoped = {kind: 'search', location_id: 'home', data: {action: 'search', query: '咖啡', app_id: 'meituan'}};
  const unknown = {kind: 'search', location_id: 'home',
    data: {action: 'search', query: '咖啡', app_id: 'no-such-app'}};
  assert.equal(api.activityPhrase(unscoped, [null], new Map()), '搜索咖啡');
  assert.equal(api.activityPhrase(scoped, [null], new Map()), '搜索咖啡（美团）');
  assert.deepEqual(errors, []);
  assert.equal(api.activityPhrase(unknown, [null], new Map()), '搜索咖啡（名称缺失（no-such-app））');
  assert.deepEqual(errors, ['Missing recorded object name: no-such-app']);
  const activity = (status, elapsed, appId) => ({activity_id: 'search-1', agent_id: 1, kind: 'search',
    location_id: 'home', status, planned_duration_seconds: 240, elapsed_seconds: elapsed,
    data: {action: 'search', query: '咖啡', app_id: appId}});
  const view = await viewer([
    event('action_accepted', {status: 'in_progress', activity: activity('active', 0, null)},
      {activity_id: 'search-1'}),
    event('activity_progress', {interval_start: epoch, interval_end: epoch + 240,
      activity: activity('completed', 240, 'meituan')}, {activity_id: 'search-1', occurred_at: epoch + 240}),
  ]);
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), ['搜索咖啡（美团）']);
  assert.equal(view.summary(1), '已受理 · 搜索咖啡 · 计划 4分');
  assert.equal(view.summary(2), '活动段 · 搜索咖啡（美团） · 已完成 · 已进行 4分');
  assert.deepEqual(view.errors, []);
});

test('assistant wording formats app name and 24-codepoint prompt summary and reports missing bindings', async t => {
  const {api, errors} = wording();
  const catalog = {...CASES.catalog, apps: [...CASES.catalog.apps,
    {app_id: 'chatgpt', name: 'ChatGPT', role: 'assistant'},
    {app_id: 'claude', name: 'Claude', role: 'assistant'}]};
  assert.deepEqual([...await loadCaseCatalog(api, catalog)], []);
  const shortAsk = {kind: 'assistant', location_id: 'home',
    data: {action: 'assistant', app_id: 'chatgpt', prompt: '今天中午吃什么比较清淡'}};
  const longAsk = {kind: 'assistant', location_id: 'home',
    data: {action: 'assistant', app_id: 'claude', prompt: '  第一句问题 | 第二句\n带换行的追问内容刚好超过二十四个字了  '}};
  const missingApp = {kind: 'assistant', location_id: 'home',
    data: {action: 'assistant', app_id: 'no-such-bot', prompt: '推荐咖啡'}};
  const blankPrompt = {kind: 'assistant', location_id: 'home',
    data: {action: 'assistant', app_id: 'chatgpt', prompt: '   '}};
  assert.equal(api.activityPhrase(shortAsk, [null], new Map()), '咨询ChatGPT：今天中午吃什么比较清淡');
  assert.equal(api.activityPhrase(longAsk, [null], new Map()),
    '咨询Claude：第一句问题 ｜ 第二句 带换行的追问内容刚好超过…');
  assert.deepEqual(errors, []);
  assert.equal(api.activityPhrase(missingApp, [null], new Map()), '咨询名称缺失（no-such-bot）：推荐咖啡');
  assert.equal(api.activityPhrase(blankPrompt, [null], new Map()), '咨询ChatGPT：名称缺失（prompt）');
  assert.deepEqual(errors, ['Missing recorded object name: no-such-bot', 'Missing recorded object name: prompt']);
  const activity = (status, elapsed) => ({activity_id: 'assistant-1', agent_id: 1, kind: 'assistant',
    location_id: 'home', status, planned_duration_seconds: 180, elapsed_seconds: elapsed,
    data: {action: 'assistant', app_id: 'chatgpt', prompt: '附近有什么清淡午饭'}});
  const view = await viewer([
    event('action_accepted', {status: 'in_progress', activity: activity('active', 0)}, {activity_id: 'assistant-1'}),
    event('activity_progress', {interval_start: epoch, interval_end: epoch + 180,
      activity: activity('completed', 180)}, {activity_id: 'assistant-1', occurred_at: epoch + 180}),
  ], {catalog});
  t.after(() => view.close());
  assert.deepEqual(targets(view.activities()), ['咨询ChatGPT：附近有什么清淡午饭']);
  assert.equal(view.summary(1), '已受理 · 咨询ChatGPT：附近有什么清淡午饭 · 计划 3分');
  assert.equal(view.summary(2), '活动段 · 咨询ChatGPT：附近有什么清淡午饭 · 已完成 · 已进行 3分');
  assert.deepEqual(view.errors, []);
});
