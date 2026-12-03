'use strict';

/** @brief 活动日历只消费真实活动事件，验证当地日期、实际区间及来源原文。 */
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {viewer, event, tableRows, withCatalog} = require('./run_viewer_harness.cjs');
const at = value => Date.parse(value)/1000;

/** @brief 一条受理与若干结算记录，间隔为空时就是尚未结算的活动。 */
function activity(id, start, intervals, options={}){
  const snapshot = {activity_id:id, kind:options.app?'interact':'sleep', location_id:'home', started_at:start,
    data:options.app?{action:'interact',app_id:options.app,content_id:options.content}: {}, status:'active'};
  const envelope = {activity_id:id,agent_id:options.agent??1};
  return [event('action_accepted',{status:'in_progress',activity:snapshot},{...envelope,occurred_at:start}),
    ...intervals.map(([from,to])=>event('activity_progress',{
      activity:{...snapshot,status:'completed',ended_at:to},interval_start:from,interval_end:to},
    {...envelope,occurred_at:to}))];
}

/** @brief 日历主体不含当天活动的折叠表格。 */
const calendar = view => view.get('#act-body').innerHTML.split('<details class="calendar-table"')[0];
const date = view => /id="calendar-date"[^>]*value="([^"]+)"/.exec(calendar(view))[1];
const bars = view => [...calendar(view).matchAll(/class="act-lane-bar" style="left:([^%]+)%;width:([^%]+)%/g)]
  .map(match=>({left:Number(match[1]),width:Number(match[2])}));
const choose = (view,day) => view.get('#calendar-date').onchange({target:{value:day}});
const ordered = rows => rows.sort((left,right)=>left.occurred_at-right.occurred_at);
const select = (view,index) => view.get('#calendar-activity').onchange({target:{value:String(index)}});
const zoom = (view,span) => view.get('#calendar-zoom').onchange({target:{value:String(span)}});
const detail = view => view.get('#activity-detail').innerHTML;
const laneCount = view => Number(/data-lanes="(\d+)"/.exec(calendar(view))[1]);

test('calendar and activity table share the selected day and clip cross-day intervals without changing sources', async t=>{
  const start = at('2026-01-05T23:50:00+08:00'), end = at('2026-01-06T00:20:00+08:00');
  const later = at('2026-01-08T08:00:00+08:00');
  const view = await viewer([...activity('night',start,[[start,end]]),...activity('later',later,[[later,later+600]])]);
  t.after(()=>view.close());
  const original=JSON.stringify(view.state.acts);
  view.activities();
  assert.equal(date(view),'2026-01-05');
  assert.deepEqual(bars(view),[{left:85800/86400*100,width:600/86400*100}]);
  let rows=tableRows(view.get('#act-body').innerHTML,'act-table');
  assert.equal(rows.length,1);
  assert.deepEqual([rows[0][0],rows[0][4],rows[0][5]],['01/05 23:50','01/06 00:00','10分']);
  select(view,0);
  assert.match(detail(view),/23:50:00–次日 00:00:00 · 当天已结算 10分/);
  view.get('#calendar-next').onclick();
  assert.equal(date(view),'2026-01-06');
  assert.deepEqual(bars(view),[{left:0,width:1200/86400*100}]);
  rows=tableRows(view.get('#act-body').innerHTML,'act-table');
  assert.equal(rows.length,1);
  assert.deepEqual([rows[0][0],rows[0][4],rows[0][5]],['01/06 00:00','01/06 00:20','20分']);
  select(view,0);
  assert.match(detail(view),/00:00:00–00:20:00 · 当天已结算 20分/);
  view.get('#calendar-next').onclick();
  assert.equal(date(view),'2026-01-07');
  assert.match(calendar(view),/当天没有活动记录/);
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,0);
  assert.match(view.get('#act-body').innerHTML,/当天共 0 项活动/);
  assert.doesNotMatch(view.get('#act-body').innerHTML,/<span class="sw"/);
  choose(view,'2026-01-08');
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,1);
  assert.match(view.get('#act-body').innerHTML,/当天活动表 · 2026-01-08/);
  choose(view,'2026-01-07');
  view.get('#calendar-prev').onclick();
  assert.equal(date(view),'2026-01-06');
  assert.match(calendar(view),/Asia\/Shanghai/);
  assert.equal(JSON.stringify(view.state.acts),original);
});

test('calendar aligns hourly grid lines and ticks on narrow and wide 23-hour, 24-hour and 25-hour days', async t=>{
  const css=readFileSync(path.join(__dirname,'../../../tools/run-viewer-activities.css'),'utf8');
  assert.match(css,/var\(--line\) var\(--calendar-step\)\)/);
  assert.match(css,/\.calendar-scroll\{container-type:inline-size;/);
  assert.match(css,/\.calendar-grid\{width:100%\}/);
  assert.match(css,/\.calendar-scroll\{[^}]*max-height:320px/);
  assert.match(css,/\.calendar-picker input,\.calendar-picker select\{width:100%;min-width:0;max-width:100%/);
  for (const [day,start,end,hours,missing] of [
    ['2026-03-07','2026-03-07T00:00:00-05:00','2026-03-08T00:00:00-05:00',24,null],
    ['2026-03-08','2026-03-08T00:00:00-05:00','2026-03-09T00:00:00-04:00',23,'02:00'],
    ['2026-11-01','2026-11-01T00:00:00-04:00','2026-11-02T00:00:00-05:00',25,null],
  ]){
    const view = await viewer(activity(day,at(start),[[at(start),at(end)]]),{timezone:'America/New_York'});
    t.after(()=>view.close());
    view.activities();
    assert.equal(date(view),day);
    assert.deepEqual(bars(view),[{left:0,width:100}]);
    const step=Number(/--calendar-step:([^%]+)%/.exec(calendar(view))[1]);
    const axis = calendar(view).split('<div class="calendar-axis">')[1].split('</div>')[0];
    const ticks=[...axis.matchAll(/style="left:([^%]+)%"/g)].map(match=>Number(match[1]));
    for (const width of [320,600,2400]){
      for (const [index,tick] of ticks.slice(0,-1).entries()){
        assert.ok(Math.abs(width*step/100*index-width*tick/100)<1e-9);
      }
    }
    assert.equal(step,3/hours*100);
    select(view,0);
    assert.match(detail(view),new RegExp(`当天已结算 ${hours}小时`));
    zoom(view,21600);
    const hourAxis = calendar(view).split('<div class="calendar-axis">')[1].split('</div>')[0];
    if (missing) assert.ok(!hourAxis.includes(`>${missing}</span>`));
    else assert.equal((hourAxis.match(/>01:00<\/span>/g)||[]).length,hours===25?2:1);
    if (hours===25){
      zoom(view,3600);
      view.get('#calendar-later').onclick();
      assert.match(calendar(view),/GMT-4 01:00–GMT-5 01:00/);
    }
  }
});

test('a local day starts at its first instant when daylight saving time skips local midnight', async t=>{
  const span = view => {
    const day = view.run('ActivityCalendar.selectedDay()');
    return [day.date,day.start,day.end];
  };
  const range = view => /class="calendar-range">([^·]+) ·/.exec(calendar(view))[1];
  // 多伦多 1919-03-30 在 23:30 拨到次日 00:30：零点不存在，切换也不在旧偏移的零点，只能逐秒二分找到切换时刻。
  for (const [tz,previous,day,previousStart,dayStart,nextStart,ranges,lateClock='23:30'] of [
    ['America/Toronto','1919-03-30','1919-03-31','1919-03-30T00:00:00-05:00','1919-03-31T00:30:00-04:00',
      '1919-04-01T00:00:00-04:00',['GMT-5 00:00–GMT-4 00:30','GMT-4 00:30–GMT-4 00:00'],'23:00'],
    ['Asia/Beirut','2026-03-28','2026-03-29','2026-03-28T00:00:00+02:00','2026-03-29T01:00:00+03:00',
      '2026-03-30T00:00:00+03:00',['GMT+2 00:00–GMT+3 01:00','GMT+3 01:00–GMT+3 00:00']],
    ['Africa/Cairo','2026-04-23','2026-04-24','2026-04-23T00:00:00+02:00','2026-04-24T01:00:00+03:00',
      '2026-04-25T00:00:00+03:00',['GMT+2 00:00–GMT+3 01:00','GMT+3 01:00–GMT+3 00:00']],
    ['Asia/Beirut','2026-10-24','2026-10-25','2026-10-24T00:00:00+03:00','2026-10-25T00:00:00+02:00',
      '2026-10-26T00:00:00+02:00',['GMT+3 00:00–GMT+2 00:00','GMT+2 00:00–GMT+2 00:00']],
    ['America/New_York','2026-10-31','2026-11-01','2026-10-31T00:00:00-04:00','2026-11-01T00:00:00-04:00',
      '2026-11-02T00:00:00-05:00',['GMT-4 00:00–GMT-4 00:00','GMT-4 00:00–GMT-5 00:00']],
    ['Asia/Shanghai','2026-01-05','2026-01-06','2026-01-05T00:00:00+08:00','2026-01-06T00:00:00+08:00',
      '2026-01-07T00:00:00+08:00',['GMT+8 00:00–GMT+8 00:00','GMT+8 00:00–GMT+8 00:00']],
  ]){
    const first=at(previousStart),second=at(dayStart),last=at(nextStart),late=second-1800,evening=last-4*3600;
    const view = await viewer([...activity('late',late,[[late,late+1200]]),
      ...activity('evening',evening,[[evening,evening+600]])],{timezone:tz});
    t.after(()=>view.close());
    view.activities();
    assert.equal(date(view),previous);
    assert.deepEqual(span(view),[previous,first,second]);
    assert.equal(range(view),ranges[0]);
    assert.deepEqual(bars(view),[{left:(late-first)/(second-first)*100,width:1200/(second-first)*100}]);
    let rows=tableRows(view.get('#act-body').innerHTML,'act-table');
    assert.deepEqual(rows.map(row=>row[0]),[`${previous.slice(5).replace('-','/')} ${lateClock}`]);
    choose(view,day);
    assert.equal(date(view),day);
    assert.deepEqual(span(view),[day,second,last]);
    assert.equal(range(view),ranges[1]);
    assert.deepEqual(bars(view),[{left:(evening-second)/(last-second)*100,width:600/(last-second)*100}]);
    rows=tableRows(view.get('#act-body').innerHTML,'act-table');
    assert.deepEqual(rows.map(row=>row[0]),[`${day.slice(5).replace('-','/')} 20:00`]);
  }
});

test('an export with recorded time but no activities still offers its local dates', async t=>{
  const start=at('2026-01-05T06:00:00+08:00'),end=at('2026-01-07T22:00:00+08:00');
  const view=await viewer([event('run_started',{}, {occurred_at:start}),
    event('run_ended',{}, {occurred_at:end})]);
  t.after(()=>view.close());
  view.activities();
  assert.equal(date(view),'2026-01-05');
  assert.match(calendar(view),/min="2026-01-05" max="2026-01-07"/);
  assert.match(calendar(view),/当天没有活动记录/);
  assert.deepEqual(tableRows(view.get('#act-body').innerHTML,'act-table'),[]);
  view.get('#calendar-next').onclick();
  assert.equal(date(view),'2026-01-06');
  choose(view,'2026-01-07');
  assert.match(calendar(view),/id="calendar-next" disabled/);
  view.get('#calendar-next').onclick();
  assert.equal(date(view),'2026-01-07');
  assert.match(calendar(view),/当天没有活动记录/);
});

test('calendar preserves overlapping intervals, pause gaps and readable five-second activities', async t=>{
  const start=at('2026-01-05T08:00:00+08:00');
  const view=await viewer(ordered([
    ...activity('paused',start,[[start,start+300],[start+1200,start+1500]]),
    ...activity('parallel',start+120,[[start+120,start+180]]),
    ...activity('short',start+1800,[[start+1800,start+1805]]),
    ...activity('pending',start+2400,[]),
  ]));
  t.after(()=>view.close());
  view.activities();
  assert.equal(bars(view).length,4);
  assert.deepEqual(bars(view).map(bar=>bar.width),[300,60,300,5].map(seconds=>seconds/86400*100));
  assert.equal(laneCount(view),2);
  const rows=tableRows(view.get('#act-body').innerHTML,'act-table');
  assert.equal(rows[0][5],'10分');
  assert.deepEqual([rows[3][0],rows[3][4],rows[3][5]],['01/05 08:40','—','—']);
  select(view,0);
  assert.match(detail(view),/08:00:00–08:05:00、08:20:00–08:25:00/);
  assert.equal(view.get('calendar-bar:0').attributes['aria-pressed'],'true');
  assert.equal(view.get('calendar-bar:1').attributes['aria-pressed'],'false');
  assert.equal(view.get('calendar-bar:2').attributes['aria-pressed'],'true');
  select(view,2);
  assert.match(detail(view),/08:30:00–08:30:05 · 当天已结算 5秒/);
  select(view,3);
  assert.match(detail(view),/尚无结算区间/);
  assert.equal((calendar(view).match(/class="act-lane-label"/g)||[]).length,0);
  view.get('#act-body').onclick({target:{closest(selector){
    return selector==='[data-calendar-row]' ? {dataset:{calendarRow:'0',calendarCenter:String(start+1350)}} : null;
  }}});
  zoom(view,3600);
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,4);
  assert.match(calendar(view),/07:52:30–GMT\+8 08:52:30/);
  assert.match(detail(view),/08:00:00–08:05:00、08:20:00–08:25:00/);
  assert.equal(view.get('calendar-bar:0').attributes['aria-pressed'],'true');
  assert.equal(view.get('calendar-bar:2').attributes['aria-pressed'],'true');
});

test('person changes and new exports reset the date while table sorting preserves it', async t=>{
  const one=at('2026-01-05T08:00:00+08:00'),two=at('2026-01-08T09:00:00+08:00');
  const view=await viewer([...activity('one',one,[[one,one+60]]),...activity('two',two,[[two,two+60]],{agent:2})]);
  t.after(()=>view.close());
  view.activities();
  choose(view,'2026-01-06');
  view.get('#activity-table').ontoggle({target:{open:true}});
  view.run("AT.sortKey='kind'; AT.sortDir=-1");
  view.activities();
  assert.equal(date(view),'2026-01-06');
  assert.match(view.get('#act-body').innerHTML,/<details class="calendar-table" id="activity-table" open>/);
  view.get('#agent-filter').value='2';
  view.activities();
  assert.equal(date(view),'2026-01-08');
  assert.equal(bars(view).length,1);
  view.get('#agent-filter').value='1';
  view.activities();
  assert.equal(date(view),'2026-01-05');
  const next=at('2026-04-20T11:00:00+09:00');
  await view.reload(activity('new',next,[[next,next+60]]),{timezone:'Asia/Tokyo'});
  view.activities();
  assert.equal(date(view),'2026-04-20');
  assert.match(calendar(view),/Asia\/Tokyo/);
});

test('daily table paging resets on date changes while zoom preserves all activities of the day', async t=>{
  const first=at('2026-01-05T08:00:00+08:00'),second=first+86400;
  const records=Array.from({length:55},(_,index)=>activity(`a-${index}`,first+index*600,
    [[first+index*600,first+index*600+60]])).flat();
  const view=await viewer([...records,...activity('next',second,[[second,second+60]],
    {app:'bilibili',content:'c-article'})]);
  t.after(()=>view.close());
  view.activities();
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,50);
  assert.match(view.get('#act-body').innerHTML,/当天共 55 项活动/);
  view.get('#at-next').onclick();
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,5);
  select(view,0);
  zoom(view,3600);
  assert.equal(view.run('AT.page'),1);
  assert.match(view.get('#act-body').innerHTML,/当天共 55 项活动/);
  choose(view,'2026-01-06');
  assert.equal(view.run('AT.page'),0);
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,1);
  assert.match(view.get('#act-body').innerHTML,/当天共 1 项活动/);
  const legend=view.get('#act-body').innerHTML.split('<div class="legend"')[1].split('</div>')[0];
  assert.doesNotMatch(legend,/睡眠/);
  choose(view,'2026-01-05');
  assert.equal(tableRows(view.get('#act-body').innerHTML,'act-table').length,50);
});

test('sessions clip to the selected day and list only activities executed or accepted that day', async t=>{
  const first=at('2026-01-05T23:50:00+08:00'),midnight=first+600,last=midnight+86400;
  const session=(name,start,end,ids,agent=1)=>({name,started_at:start,ended_at:end,activity_ids:ids,
    agent_id:agent,kind:'stay',status:end===null?'active':'ended'});
  const world={activities:[{activity_id:'before',name:'前一天活动'},{activity_id:'after',name:'当天活动'}],
    sessions:{past:session('昨天结束',first,midnight,['before']),
      crossing:session('跨日停留',first,last,['before','after']),
      ongoing:session('尚未结束',midnight+1200,null,['after']),
      point:session('当天开始并结束',midnight+1800,midnight+1800,[]),
      future:session('明天开始',last,last+60,[]),
      other:session('其他人物',midnight,midnight+600,[],2)}};
  const view=await viewer([...activity('before',first,[[first,midnight]]),
    ...activity('after',midnight,[[midnight,midnight+600]]),event('run_ended',{}, {occurred_at:last+60})],{world});
  t.after(()=>view.close());
  view.activities();
  choose(view,'2026-01-06');
  const rows=tableRows(view.get('#act-body').innerHTML,'session-table');
  assert.deepEqual(rows.map(row=>row[2]),['跨日停留','其他人物','尚未结束','当天开始并结束']);
  assert.deepEqual([rows[0][0].trim(),rows[0][4].trim(),rows[0][6]],
    ['01/06 00:00','01/07 00:00','当天活动']);
  assert.equal(rows[2][4].trim(),'01/07 00:00');
  assert.equal(rows[3][0].trim(),rows[3][4].trim());
  assert.match(view.get('#act-body').innerHTML,/<th>会话最终状态<\/th>/);
  view.get('#agent-filter').value='1';
  view.activities();
  choose(view,'2026-01-06');
  assert.equal(tableRows(view.get('#act-body').innerHTML,'session-table').length,3);
});

test('cross-midnight continuous uses keep all members and link only to their own recorded events', async t=>{
  const start=at('2026-01-05T23:50:00+08:00'),midnight=at('2026-01-06T00:00:00+08:00');
  const view=await viewer(ordered([
    ...activity('first',start,[[start,midnight]],{app:'bilibili',content:'c-article'}),
    event('observation',{unrelated:'must not be linked'},{occurred_at:start+60}),
    ...activity('second',midnight,[[midnight,midnight+600]],{app:'bilibili',content:'c-image'}),
  ]));
  t.after(()=>view.close());
  view.activities();
  choose(view,'2026-01-06');
  assert.equal(bars(view).length,1);
  assert.match(calendar(view),/使用哔哩哔哩《测试文章》《测试图文》/);
  const rows=tableRows(view.get('#act-body').innerHTML,'act-table');
  assert.equal(rows.length,1);
  assert.equal(rows[0][3],'使用哔哩哔哩《测试图文》');
  assert.match(rows[0][6],/第 2 段，共 2 段/);
  view.run('ActivityCalendar.select(0)');
  const detail=view.get('#activity-detail').innerHTML;
  const sources=[...detail.matchAll(/data-calendar-event="(\d+)"/g)].map(match=>Number(match[1]));
  assert.deepEqual(sources,[1,3,4,5]);
  assert.match(detail,/<details><summary>完整活动与来源（可跨日）<\/summary>/);
  assert.match(detail,/2026\/01\/05 23:50:00/);
  assert.match(detail,/2026\/01\/06 00:10:00/);
  await view.run('ActivityCalendar.readEvent(5)');
  const actual=JSON.parse(view.get('#calendar-event-body').textContent);
  assert.equal(actual.activity_id,'second');
  assert.equal(actual.event_seq,5);
  assert.equal(view.state.bodyCache.has(2),false);
});

test('event read failures are visible and a previous day read cannot overwrite the next selection', async t=>{
  const start=at('2026-01-05T23:50:00+08:00'),end=start+1200;
  const view=await viewer(activity('night',start,[[start,end]]));
  t.after(()=>view.close());
  view.activities();
  view.run('ActivityCalendar.select(0)');
  let release;
  const original=view.state.eventsFile;
  view.state.eventsFile={slice(...args){return {async text(){await new Promise(resolve=>{release=resolve;});
    return original.slice(...args).text();}};}};
  const pending=view.run('ActivityCalendar.readEvent(1)');
  choose(view,'2026-01-06');
  view.run('ActivityCalendar.select(0)');
  view.get('#calendar-event-body').textContent='new selection';
  release();
  await pending;
  assert.equal(view.get('#calendar-event-body').textContent,'new selection');
  view.state.eventsFile={slice(){throw new Error('Selected event was removed');}};
  await view.run('ActivityCalendar.readEvent(2)');
  assert.equal(view.get('#calendar-event-body').textContent,'读取失败：Selected event was removed');
  assert.ok(view.errors.includes('Activity event body could not be read: 2 Selected event was removed'));
});

test('ninety-six touching activities with long labels share one row and retain every choice', async t=>{
  const start=at('2026-01-05T00:00:00+08:00');
  const content='long-name',title='完整活动名称必须保留'.repeat(40);
  const records=Array.from({length:96},(_,index)=>activity(`a-${index}`,start+index*900,
    [[start+index*900,start+(index+1)*900]],{app:index%2?'bilibili':'douyin',content})).flat();
  const view=await viewer(ordered(records),{catalog:withCatalog({contents:[{content_id:content,title}]})});
  t.after(()=>view.close());
  view.activities();
  assert.equal(bars(view).length,96);
  assert.equal(laneCount(view),1);
  assert.match(calendar(view),/data-lanes="1" style="height:32px"/);
  const choices=calendar(view).split('id="calendar-activity">')[1].split('</select>')[0];
  assert.equal((choices.match(/<option value="\d+"/g)||[]).length,96);
  select(view,95);
  assert.ok(detail(view).includes(title));
  assert.match(detail(view),/23:45:00–次日 00:00:00/);
  assert.doesNotMatch(view.get('#act-body').innerHTML,/<details class="calendar-table" id="activity-table" open>/);
});

test('row count equals real concurrency and paused gaps can be reused by another activity', async t=>{
  const start=at('2026-01-05T08:00:00+08:00');
  const view=await viewer(ordered([
    ...activity('paused',start,[[start,start+300],[start+600,start+900]]),
    ...activity('inside-gap',start+300,[[start+300,start+600]]),
    ...activity('overlap',start+30,[[start+30,start+700]]),
    ...activity('third',start+300,[[start+300,start+400]]),
  ]));
  t.after(()=>view.close());
  view.activities();
  assert.equal(laneCount(view),3);
  const rendered=[...calendar(view).matchAll(/left:([^%]+)%;width:([^%]+)%;top:(\d+)px/g)]
    .map(([,left,width,top])=>({from:Number(left),to:Number(left)+Number(width),top}));
  for(const one of rendered) for(const two of rendered){
    if(one!==two && one.top===two.top) assert.ok(one.to<=two.from+1e-9 || two.to<=one.from+1e-9);
  }
  assert.equal(rendered[0].top,rendered.find(item=>Math.abs(item.from-(8*3600+300)/86400*100)<1e-9).top);
  const many=await viewer(ordered(Array.from({length:40},(_,index)=>
    activity(`parallel-${index}`,start,[[start,start+600]])).flat()));
  t.after(()=>many.close());
  many.activities();
  assert.equal(laneCount(many),40);
  assert.equal(bars(many).length,40);
  select(many,39);
  assert.match(detail(many),/08:00:00–08:10:00/);
});

test('search and zoom reach off-screen short activities and preserve the selected identity', async t=>{
  const start=at('2026-01-05T08:00:00+08:00'),late=at('2026-01-05T20:00:00+08:00');
  const view=await viewer(ordered([
    ...activity('early',start,[[start,start+600]],{app:'bilibili',content:'c-article'}),
    ...activity('late',late,[[late,late+5]],{app:'douyin',content:'c-short'}),
    ...activity('pending',late+120,[],{agent:2}),
  ]));
  t.after(()=>view.close());
  view.activities();
  select(view,0);
  zoom(view,3600);
  assert.match(calendar(view),/07:30–GMT\+8 08:30/);
  assert.equal(bars(view).length,1);
  view.get('#calendar-search').oninput({target:{value:'抖音'}});
  assert.match(view.get('#calendar-activity').innerHTML,/<option value="1"/);
  assert.doesNotMatch(view.get('#calendar-activity').innerHTML,/<option value="0"/);
  select(view,1);
  assert.match(calendar(view),/19:30–GMT\+8 20:30/);
  assert.match(detail(view),/20:00:00–20:00:05 · 当天已结算 5秒/);
  assert.equal(bars(view)[0].width,5/3600*100);
  view.get('#calendar-later').onclick();
  assert.equal(bars(view).length,0);
  zoom(view,21600);
  assert.match(calendar(view),/17:00–GMT\+8 23:00/);
  assert.match(detail(view),/使用抖音/);
  view.run("AT.sortKey='kind'; AT.sortDir=-1");
  view.activities();
  assert.match(detail(view),/使用抖音/);
  view.get('#calendar-search').oninput({target:{value:'不存在的活动'}});
  assert.match(view.get('#calendar-activity').innerHTML,/没有匹配的当天活动/);
  view.get('#calendar-search').oninput({target:{value:'李明'}});
  select(view,2);
  assert.match(detail(view),/尚无结算区间/);
  assert.equal(bars(view).length,1);
  view.get('#agent-filter').value='2';
  view.activities();
  assert.match(calendar(view),/<option value="0" selected>全天/);
});

test('assistant activities render on the calendar with their own label and never merge into continuous app uses', async t=>{
  const start=at('2026-01-05T09:00:00+08:00');
  const askSnapshot=(status,elapsed)=>({activity_id:'ask-1',agent_id:1,kind:'assistant',location_id:'home',
    started_at:start+600,planned_duration_seconds:180,elapsed_seconds:elapsed,status,
    data:{action:'assistant',app_id:'chatgpt',prompt:'推荐附近午饭与咖啡'}});
  const view=await viewer(ordered([
    ...activity('watch-1',start,[[start,start+600]],{app:'bilibili',content:'c-article'}),
    event('action_accepted',{status:'in_progress',activity:askSnapshot('active',0)},
      {activity_id:'ask-1',agent_id:1,occurred_at:start+600}),
    event('activity_progress',{activity:{...askSnapshot('completed',180),ended_at:start+780},
      interval_start:start+600,interval_end:start+780},{activity_id:'ask-1',agent_id:1,occurred_at:start+780}),
    ...activity('watch-2',start+780,[[start+780,start+1380]],{app:'bilibili',content:'c-image'}),
  ]),{catalog:withCatalog({apps:[{app_id:'chatgpt',name:'ChatGPT',role:'assistant'}]})});
  t.after(()=>view.close());
  view.activities();
  assert.equal(bars(view).length,3);
  const rows=tableRows(view.get('#act-body').innerHTML,'act-table');
  assert.equal(rows.length,3);
  assert.equal(rows[1][2].replace(/<[^>]*>/g,''),'个人助手');
  assert.equal(rows[1][3],'咨询ChatGPT：推荐附近午饭与咖啡');
  assert.equal(rows[1][6],'—');
  select(view,1);
  assert.match(detail(view),/09:10:00–09:13:00 · 当天已结算 3分/);
  assert.match(detail(view),/咨询ChatGPT：推荐附近午饭与咖啡/);
  assert.deepEqual(view.errors,[]);
});

test('selecting an assistant activity displays full prompt, reply, verified cards and sub-session links', async t=>{
  const start=at('2026-01-05T11:00:00+08:00');
  const catalog=withCatalog({
    apps:[{app_id:'chatgpt',name:'ChatGPT',role:'assistant'},{app_id:'meituan',name:'美团',role:'content'}],
    goods:[{goods_id:'beef-noodles',name:'牛肉面'}],
    locations:[{location_id:'home',name:'家'},{location_id:'poi-cafe',name:'街角咖啡馆'}],
  });
  const answer={
    reply:'推荐先点一碗牛肉面补充能量，\n也可以顺路去街角咖啡馆休息。',
    goods_rows:[{goods_id:'beef-noodles',name:'假名字',price_fen:2800,store_id:'poi-cafe',selling_app_id:'meituan',
      available:true}],
    place_rows:[{location_id:'poi-cafe',name:'假地点',kind:'cafe',open_now:true,opening_hours:['08:00–22:00']}],
  };
  const askBase=(id,status,elapsed,extra={})=>({activity_id:id,agent_id:1,kind:'assistant',location_id:'home',
    started_at:start,planned_duration_seconds:180,elapsed_seconds:elapsed,status,
    data:{action:'assistant',app_id:'chatgpt',thread_turn:1,new_chat:true,
      prompt:'今天中午吃什么比较合适？<script>x</script>',...extra}});
  const req1={model:'gpt-4o',messages:[{role:'system',content:'你是个人助手 ChatGPT。'},
    {role:'user',content:'{"prompt":"今天中午吃什么"}'}]};
  const req2={model:'gpt-4o',messages:[...req1.messages]};
  const res1={choices:[{message:{content:'',tool_calls:[{id:'t1',type:'function',
    function:{name:'query_memories',arguments:'{}'}}]}}]};
  const res2={choices:[{message:{content:'',tool_calls:[{id:'t2',type:'function',
    function:{name:'submit_assistant_reply',arguments:'{}'}}]}}]};
  const view=await viewer(ordered([
    event('action_requested',{tool_name:'ask_assistant',
      request:{app:'ChatGPT',prompt:'今天中午吃什么比较合适？<script>x</script>',new_chat:true}},
    {action_id:'act-ask-1',occurred_at:start}),
    event('action_accepted',{status:'in_progress',activity:askBase('ask-1','active',0)},
      {action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start}),
    event('model_request',{phase:'request',purpose:'assistant_session',call_id:'c1',attempt:1,request:req1},
      {event_id:'mr-1',action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+60}),
    event('model_response',{phase:'response',purpose:'assistant_session',call_id:'c1',response:res1},
      {caused_by:['mr-1'],action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+60}),
    event('model_request',{phase:'request',purpose:'assistant_session',call_id:'c2',attempt:1,request:req2},
      {event_id:'mr-2',action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+120}),
    event('model_response',{phase:'response',purpose:'assistant_session',call_id:'c2',response:res2},
      {caused_by:['mr-2'],action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+120}),
    event('activity_progress',{activity:{...askBase('ask-1','completed',180,{answer}),ended_at:start+180},
      interval_start:start,interval_end:start+180},{action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+180}),
    event('action_result',{status:'completed',message:'Activity completed',
      activity:{...askBase('ask-1','completed',180,{answer}),ended_at:start+180}},
    {action_id:'act-ask-1',activity_id:'ask-1',occurred_at:start+180}),
    event('action_accepted',{status:'in_progress',
      activity:{...askBase('ask-2','active',0,{thread_turn:2,new_chat:false,prompt:'晚饭呢？'}),
        started_at:start+300}},{action_id:'act-ask-2',activity_id:'ask-2',occurred_at:start+300}),
    event('action_accepted',{status:'in_progress',
      activity:{...askBase('ask-3','active',0,{thread_turn:3,new_chat:false,prompt:'夜宵取消了'}),
        started_at:start+600}},{action_id:'act-ask-3',activity_id:'ask-3',occurred_at:start+600}),
    event('activity_progress',{activity:{...askBase('ask-3','cancelled',60,
      {thread_turn:3,new_chat:false,prompt:'夜宵取消了'}),started_at:start+600,ended_at:start+660},
      interval_start:start+600,interval_end:start+660},
    {action_id:'act-ask-3',activity_id:'ask-3',occurred_at:start+660}),
  ]),{catalog});
  t.after(()=>view.close());
  view.activities();
  select(view,0);
  const html=detail(view);
  assert.ok(html.includes('个人助手交互记录'));
  assert.ok(html.includes('咨询ChatGPT · 第 1 轮（新对话） · 已完成'));
  assert.ok(html.includes('今天中午吃什么比较合适？&lt;script&gt;x&lt;/script&gt;'));
  assert.ok(!html.includes('<script>x</script>'));
  assert.ok(html.includes('推荐先点一碗牛肉面补充能量'));
  assert.ok(html.includes('牛肉面 · ¥28.00 · 街角咖啡馆 · 经美团 · 可下单'));
  assert.ok(html.includes('街角咖啡馆（cafe） · 08:00–22:00 · 营业中'));
  assert.ok(!html.includes('假名字') && !html.includes('假地点'));
  assert.ok(html.includes('子会话检索轨迹（共 2 轮）'));
  assert.ok(html.includes('调用 query_memories') && html.includes('调用 submit_assistant_reply'));
  for(const label of ['请求 #1','受理 #2','子会话请求 #3','子会话响应 #4','进度 #7','结果 #8']){
    assert.ok(html.includes(label),label);
  }
  await view.run('ActivityCalendar.readEvent(4)');
  assert.equal(JSON.parse(view.get('#calendar-event-body').textContent).event_seq,4);
  await view.get('#act-body').onclick({target:{closest(sel){
    return sel==='[data-assistant-context]'?{dataset:{assistantContext:'3'}}:null;
  }}});
  assert.equal(view.state.view,'context');
  assert.ok(view.get('#ctx-body').innerHTML.includes('value="3" selected'));
  view.activities();
  select(view,1);
  assert.ok(detail(view).includes('等待个人助手回复（尚未结算完成）'));
  select(view,2);
  assert.ok(detail(view).includes('没有答完（已取消）'));
  assert.deepEqual(view.errors,[]);
});
