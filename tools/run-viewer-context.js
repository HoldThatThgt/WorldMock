'use strict';

/** @brief 按七层请求合同解析归档模型请求，所有展示文字保留输入原文。 */
const ViewerContext = {};
{
  const LIFE_ROLE = '你是模拟世界中的一个人物，依据人设层选择下一步行动；世界的时间、状态与结算由环境负责。';
  const USER_LAYERS = [['persona', '人设层'], ['memory', '记忆层'], ['todo', '待办层'], ['tool', '工具层'],
    ['environment', '环境层'], ['progress', '进度层']];
  const LABELS = {system: '系统层', tools: '工具定义', message: '完整消息', ...Object.fromEntries(USER_LAYERS)};
  const UNVERIFIED = '未经核验';
  const rules = {
    system: {
      label: '系统层', source: 'src/worldmock/agents/prompt/life_prompt.py · LIFE_SYSTEM_LAYER、system_message',
      fill: '固定交互规则按紧凑 JSON 写入 system 消息；整次运行逐字节相同，不追加预算或阶段文字。',
      steps: [
        ['每次复用', '同一运行的每个行动请求使用同一份系统层。'],
        ['规则唯一', '机制只写在系统层，工具描述只说明用途。'],
        ['识别依据', '查看器按 layer=系统层 与人物角色原文识别行动请求。'],
      ],
    },
    tool: {
      label: '工具层', source: 'src/worldmock/simulation_engine/observation/targets/tool_layer.py · tool_layer、availability',
      fill: '环境输出顶层工具层.gate（全局槽位/睡眠/在途/待收尾门禁）与核心常驻可操作目标；非常驻目标由 lookup_targets 按需分页载入。',
      steps: [
        ['顶层门禁', '工具层.gate 统一宣告全局阻塞条件；目标行级 available 与 reason 仅反映目标自身固有条件。'],
        ['核心常驻', '仅收入停留地点、关键锚点、进行中/待收尾活动、可达内容 app 与本周期 lookup_targets 已载入目标。'],
        ['增量同步', '同日日会话通过 role=tool 差量按 group_deltas 增量更新，不再每轮全城展开。'],
      ],
    },
    persona: {
      label: '人设层', source: 'src/worldmock/agents/prompt/life_persona.py · persona_layer',
      fill: '宿主从人物卡片的结构化字段与姓名构建身份、作息、习惯、口味与关系，整次运行逐字节相同。',
      steps: [
        ['卡片来源', '新建运行时保存卡片的结构化字段，不含当下处境；没有卡片的人物只有姓名，其余为 null 或空列表。'],
        ['关系合并', '卡片关系按名称登记；关系内容保留人物卡片原文。'],
        ['不含看法', '收尾时写下的看法不进人设层：当天在记忆层「今天」以「看法·对象：」出现，过了零点只在回顾和 search_memory 里。'],
      ],
    },
    memory: {
      label: '记忆层',
      source: 'src/worldmock/simulation_engine/observation/layers/memory_layer.py · memory_view；'
        + 'src/worldmock/simulation_engine/observation/memory/',
      fill: '环境从已提交事件与回顾事件派生「可查」「近三天」「今天」三部分，并在日内 Compaction 重建时附带可选「折叠摘要」。',
      steps: [
        ['今天', '今天的每次唤醒一条（同日 search_world / ask_assistant 挂起与恢复按 wakeup_id 归并），提交后从下一次唤醒起可见；'
          + '每条「核验」与「自述」合计至多 120 字，全文用 search_memory 查「今天」。'],
        ['近三天', '过了零点，模型把前一天每类的条目整理成一段回顾；饮食和生活取最近三天，工作取最近三个有工作的日子；'
          + '整理不出时这一格写「未整理」，那天没有这类事时这一格省略。'],
        ['可查', '写出 search_memory 能查到的最早日期；更早的日回顾、月回顾和年回顾都要检索。'],
        ['折叠摘要', '触发日内 Compaction 时依据已提交事件与被折叠的今天条目确定性生成可选「折叠摘要」键，零额外模型调用。'],
        ['核验区分', '「核验」是环境核验的事实；「自述」和「回顾」是人物自己写下或整理的，未经核验。'],
      ],
    },
    todo: {
      label: '待办层', source: 'src/worldmock/simulation_engine/observation/layers/todo_layer.py · todo_layer',
      fill: '暂停的活动按暂停时刻排列并带恢复与收尾工具；还没办完的个人事务按记下的时刻排列，写明要办成什么、已办到哪、'
        + '备注与尚未提醒的钟点；在途订单（orders）列出下单后还没送达或取走的订单；今日计划列出目标、是否推进与提醒时刻。',
      steps: [
        ['暂停项', '恢复只能回到原地点，在别处恢复标为不可用并写明地点。'],
        ['个人事务', '未完成的个人事务取自人物状态，跨零点保留；人物在播报、暂停或收尾时记下，办没办成由环境按实际结算确认，'
          + '办成或取消即移出，提醒到点后钟点为 null。'],
        ['在途订单', '至多六行，多出的合成一行「另有 N 笔在途」。'],
        ['今日计划', '零点计划之前或当日结束之后为 null。'],
        ['目标上限', '最多八项目标，按计划顺序排列。'],
      ],
    },
    environment: {
      label: '环境层', source: 'src/worldmock/simulation_engine/observation/layers/environment_layer.py · environment_layer',
      fill: '观察时刻、身体感受文字、所在地点（停留或路程、地点类型、固定规则）、今天的上班安排（没有工作安排为 null）'
        + '与明天的日期、星期和上不上班。',
      steps: [
        ['身体感受', '只给感受文字，不给内部数值。'],
        ['所在地点', '路程中名称为「去某地的路上」，类型为实际出行方式。'],
        ['固定规则', '地点信息直接来自登记目录与当前开放时段。'],
        ['上班安排', 'duty 由场景工作安排与世界时钟求值，今日计划改不了它。'],
        ['例外说明', '日期例外改了这一天上不上班时，duty 的 note 写一句说明，例如「平常星期一上班，今天按工作安排休息」。'],
        ['明天', 'tomorrow 写下一个本地日的日期、星期和那天是工作日还是休息日；没有工作安排时 day 为 null。'],
      ],
    },
    progress: {
      label: '进度层', source: 'src/worldmock/simulation_engine/observation/layers/progress_layer.py · progress_view',
      fill: '此刻还没了结的事：进行中或待收尾的本人活动带开始记录和最新结果，上次唤醒之后新到的结果、配送、app 推送与提醒，'
        + '这段停留或路程里已经做完的搜索及其答案、个人助手咨询及其答复，以及今天被拒绝的请求，按发生时刻排列。',
      steps: [
        ['已发布界', '下界是上一次唤醒的提交，且不早于本地零点；在它之前已经了结的事在记忆层「今天」里。'],
        ['带入记录', '进行中或待收尾的本人活动和这段停留或路程里做完的搜索、个人助手咨询照样带入；离开会话后进入条目全文的「当时查到」与「当时咨询」。'],
        ['事务记录', '事务提醒到点（errand_reminder）与环境确认办成（errand_completed）两种记录只写事务名称，'
          + '由人物可见的事务事件派生；办成同时在记忆层「今天」的核验里写成「办成「事务名」」。'],
        ['容量折叠', '超过容量时把连续的未受保护记录折叠为 condensed；受保护记录不变。'],
      ],
    },
    tools: {
      label: '工具定义', source: 'src/worldmock/agents/life_agent.py · 原生工具；src/worldmock/agents/prompt/life_prompt.py · TOOL_DESCRIPTIONS',
      fill: '未配置个人助手应用时含八个世界请求工具（两个开始工具、continue_activity、search_world、三个活动控制工具与计划修订）、'
        + 'lookup_targets、recall_task_summary 与 search_memory 共十一个；配置个人助手应用时加入 ask_assistant 共十二个，'
        + '严格参数结构，整次运行字节相同。',
      steps: [
        ['稳定工具面', '不再按观察绑定枚举，名称在宿主本地按私有绑定校验；ask_assistant 仅由环境目录是否存在 role=assistant 应用决定显隐。'],
        ['全回合恒定', '同一运行的所有决策回合与截断重试保持恒定工具定义（十一或十二个）与恒定思考开关，不删减只读工具以保护前缀缓存。'],
        ['按需检索', 'lookup_targets 为零耗时、零足迹分页检索，结果只对当前周期工具层生效。'],
        ['检索上限', '一次唤醒至多查三次记忆，第四次返回 MEMORY_SEARCH_LIMIT。'],
        ['计量口径', '未提供 tools 与显式 tools: [] 分别保留；工具参数和描述均可查看。'],
      ],
    },
    message: {
      label: '日会话追加消息', source: 'src/worldmock/agents/protocol/agent_loop.py · AgentLoop.run；src/worldmock/agents/life_agent.py · decide_wakeup',
      fill: '同一自然日内延续同一日会话前缀：包含各唤醒的 assistant 调用、role=tool 边界与内部工具差量消息，以及搜索或个人助手挂起恢复与 Compaction 后的完整尾部消息。',
      steps: [
        ['工具差量', '同日后续唤醒以 role=tool 消息追加 result、boundary 与五层精细 changes，不插入第二条 user 消息。'],
        ['挂起与恢复', 'search_world 与 ask_assistant 在沙盒挂起，待子会话完成后带着 Fact Guard 核验结果恢复同一上下文继续决策。'],
        ['持续开始', '登记持续开始世界请求即结束本次唤醒沙盒，保留 pending_boundary_calls。'],
        ['未知格式', '不符合七层合同的消息不做分段，完整正文仍可查看。'],
      ],
    },
    search_session: {
      label: '搜索子会话',
      source: 'src/worldmock/agents/search/search_session.py · SearchSessionRunner；'
        + 'src/worldmock/simulation_engine/activities/search/search_catalog.py',
      fill: '由 search_world 触发并在到期时运行于隔离上下文，经 search_goods、inspect_goods_offers、search_places 与 submit_search_results 多轮检索真实目录。',
      steps: [
        ['隔离轨迹', '以 purpose=search_session 与 activity_id 归属到对应搜索活动，不进入主循环记忆与提示。'],
        ['事实守卫', 'submit_search_results 只提交已核验商品与地点 ID 及 summary，价格、运费与评分由 Fact Guard 确定性注入。'],
      ],
    },
    assistant_session: {
      label: '个人助手子会话',
      source: 'src/worldmock/agents/assistant/assistant_session.py · AssistantSessionRunner；'
        + 'src/worldmock/simulation_engine/activities/assistant/assistant_context.py',
      fill: '由 ask_assistant 触发并在到期时按所选应用路由模型运行于隔离上下文，经 query_memories、query_footprints、'
        + 'search_goods、inspect_goods_offers、search_places 与 submit_assistant_reply 多轮只读检索真实状态与目录。',
      steps: [
        ['多源检索', '经只读记忆、近期足迹与同城目录工具检索真实世界事实，最后由 submit_assistant_reply 提交正文及推荐商品/地点身份。'],
        ['隔离轨迹', '以 purpose=assistant_session 与 activity_id 归属到对应个人助手活动，跨唤醒与跨午夜保留至多十二轮本应用对话滑窗。'],
        ['事实守卫', 'submit_assistant_reply 校验引用商品与地点 ID 均出自本轮检索白名单且 reply 不含十六进制内部标识，完成后按当刻世界状态投影核验卡片。'],
      ],
    },
    digest: {
      label: '日、月、年回顾',
      source: 'src/worldmock/simulation_engine/evidence/memory_digest.py；'
        + 'src/worldmock/runtime/lifecycle/midnight.py · settle_pending_memory_digests',
      fill: '零点由模型把前一天每类的今天条目写成一段日记式的日回顾（要紧的事和当时的感受，时间只说早上、中午、下午、晚上），'
        + '每类至多 250 字；每月第一个零点把上个月的日回顾写成月回顾，每类至多 800 字；'
        + '每年第一个零点把上一年的月回顾写成年回顾，每类至多 2000 字。',
      steps: [
        ['顺序', '零点推进之后依次生成日回顾、月回顾、年回顾，然后才做零点计划；运行到终点时不生成。'],
        ['调用', '每一级每次一个调用，关闭思考，只给严格工具 submit_memory_digest，三类分开写，refs 写所依据的编号。'],
        ['校验重试', '输出被截断、参数不合格式，或正文为空、超过字数上限、依据为空或不属于这一类时附英文错误重试，'
          + '至多 reflection_validation_max_retries 次；用尽时没通过的类记为 null 并写进 fallback，运行不失败。'],
        ['记录', '回顾记成 memory_digest_generated 世界事件；它是整理出来的回忆，环境从不据此结算。'],
      ],
    },
    memory_view: {
      label: '工作区记忆视图', source: 'src/worldmock/agents/memory/life_memory.py · render_memory_view、save_step',
      fill: '工作区 MEMORY.md 由身份、至多五条已核验经历和恒为「暂无人物自述。」的自述段组成，最多四千字符。',
      steps: [
        ['每步重写', '根据当前身份与事实窗口重新生成视图。'],
        ['提示分开取值', '生活请求不读取这个文件；七层由环境与宿主分别构建。'],
        ['范围区别', '文件四千字符预算不是整个请求的容量。'],
      ],
    },
    capacity: {
      label: '请求容量与压缩', source: 'src/worldmock/agents/prompt/prompt_capacity.py · fit_request；src/worldmock/agents/life_agent.py',
      fill: '先按 compact_trigger_tokens（默认 80,000）执行确定性日内 Compaction，再由 fit_request 守护 85% 模型上下文硬上限；展示的字符数量不是 token 数。',
      steps: [
        ['阈值压缩', '日会话发送前若 prompt_tokens 达到 compact_trigger_tokens，确定性折叠前序交互组至记忆层折叠摘要，仅保留最近不超过 6 组且 16,000 tokens 内的完整尾部。'],
        ['整体计量', '仍超模型上下文容量的 85% 时对进度层做最后防线浓缩。'],
        ['保留当前', '受保护记录，以及人设层、记忆层、待办层、工具层与环境层都不被浓缩改写。'],
        ['明确失败', '仍超限则按层记录 token 数并报错，不静默截掉请求。'],
      ],
    },
  };

  /** @brief 判断值是否为非数组对象。 */
  function isObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }

  /** @brief 解析 JSON 文本；无法解析返回 undefined，由调用方决定是否记为未解析。 */
  function tryJson(text) {
    try {
      return JSON.parse(text);
    } catch (error) {
      return undefined;
    }
  }

  /** @brief system 消息是生活决策系统层 JSON：layer 为系统层且角色原文相同。 */
  function lifeSystem(request) {
    const first = request?.messages?.[0];
    if (first?.role !== 'system' || typeof first.content !== 'string' || !first.content.startsWith('{')) return false;
    const layer = tryJson(first.content);
    return isObject(layer) && layer.layer === '系统层' && layer.role === LIFE_ROLE;
  }

  /** @brief 按 purpose 与当前系统层 JSON + 工具数组识别调用阶段（选择动作、搜索子会话、个人助手子会话、其他调用）。 */
  function classify(request, purpose) {
    if (purpose === 'search_session') return {stage: 'search_session', label: '搜索子会话'};
    if (purpose === 'assistant_session') return {stage: 'assistant_session', label: '个人助手子会话'};
    if (lifeSystem(request) && Array.isArray(request.tools)) return {stage: 'action', label: '选择动作'};
    return {stage: 'other', label: purpose ? `其他调用·${purpose}` : '其他调用·未解析'};
  }

  /** @brief 统一按 Unicode 码点统计字符，不把代理对拆成两个字符。 */
  function charCount(text) {
    return Array.from(text).length;
  }

  /** @brief 附带字段或非字符串内容使用完整消息 JSON，避免丢失工具调用等记录。 */
  function messageText(message) {
    const keys = Object.keys(message || {});
    const onlyContent = keys.every(key => key === 'role' || key === 'content');
    return onlyContent && typeof message?.content === 'string' ? message.content : JSON.stringify(message);
  }

  /** @brief 为归档原文块生成稳定身份和统一计量。 */
  function makeBlock(key, text, messageIndex, role, label = LABELS[key]) {
    const id = key === 'tools' ? 'tools' : `message:${messageIndex}:${key}`;
    return {id, key, label, role, messageIndex, text, chars: charCount(text), rule: key, interpretation: 'recorded'};
  }

  /** @brief 找出顶层数组各元素的起点（开括号或逗号下标）；结构不是单个顶层数组时返回 null。 */
  function elementStarts(text) {
    if (!text.startsWith('[') || !text.endsWith(']')) return null;
    const starts = [0];
    let depth = 0, inString = false, escaped = false;
    for (let index = 0; index < text.length; index += 1) {
      const char = text[index];
      if (inString) {
        if (escaped) escaped = false;
        else if (char === '\\') escaped = true;
        else if (char === '"') inString = false;
      } else if (char === '"') {
        inString = true;
      } else if (char === '[' || char === '{') {
        depth += 1;
      } else if (char === ']' || char === '}') {
        depth -= 1;
        if (depth === 0 && index !== text.length - 1) return null;
      } else if (char === ',' && depth === 1) {
        starts.push(index);
      }
    }
    return depth === 0 && !inString ? starts : null;
  }

  /** @brief 把首个 user 按顶层数组无损切片：分隔符计入随后切片，每片可解析且层序符合七层合同才分段。 */
  function splitLayers(text) {
    const starts = elementStarts(text);
    if (!starts || starts.length !== USER_LAYERS.length) return null;
    const layers = [];
    for (const [index, start] of starts.entries()) {
      const end = starts[index + 1] ?? text.length;
      const value = tryJson(text.slice(start + 1, index + 1 < starts.length ? end : end - 1));
      const [key, name] = USER_LAYERS[index];
      if (!isObject(value) || value.layer !== name) return null;
      layers.push({key, text: text.slice(start, end), value});
    }
    return layers;
  }

  /** @brief 为未解析消息添加明确状态，并以英文记录解析失败原因。 */
  function unparsed(message, index, warnings, reason) {
    warnings.push(`消息 ${index + 1} 未解析：${reason}；完整正文已保留。`);
    console.error(`Context message ${index} was not segmented: the seven-layer contract was not matched.`);
    return [makeBlock('message', messageText(message), index, message?.role, '未解析 · 完整消息')];
  }

  /** @brief 首个 user 之外的消息整条展示；行动请求、搜索子会话与个人助手子会话的首条 system 对应各自规则。 */
  function wholeMessage(message, index, stage) {
    const role = message?.role;
    const key = role === 'system' ? 'system' : 'message';
    const label = role === 'system' ? LABELS.system : `${role || '未知角色'} · 完整消息`;
    const block = makeBlock(key, messageText(message), index, role, label);
    if (stage === 'search_session' || stage === 'assistant_session') block.rule = index === 0 ? stage : 'message';
    else if (stage !== 'action' || (role === 'system' && index !== 0)) block.rule = null;
    if (role === 'system' && block.rule === null) {
      block.label = '系统消息';
    }
    return block;
  }

  /** @brief 行动请求的首个 user 按六层切片；搜索子会话、个人助手子会话与其余轮次消息完整保留。 */
  function parseMessage(message, index, context) {
    if (index !== context.firstUser || context.stage === 'search_session' || context.stage === 'assistant_session') {
      return [wholeMessage(message, index, context.stage)];
    }
    if (context.stage === 'other') {
      const blocks = unparsed(message, index, context.warnings, '不属于七层行动请求');
      blocks[0].rule = null;
      return blocks;
    }
    const hasExtraFields = Object.keys(message).some(key => !['role', 'content'].includes(key));
    if (typeof message.content !== 'string' || hasExtraFields) {
      const blocks = unparsed(message, index, context.warnings, '消息含结构化内容或附加字段');
      return blocks;
    }
    const layers = splitLayers(message.content);
    if (!layers) return unparsed(message, index, context.warnings, '顶层数组无法无损切片、某层不可解析或层序不符');
    return layers.map(layer => ({...makeBlock(layer.key, layer.text, index, message.role),
      interpretation: 'layer', value: layer.value}));
  }

  /** @brief 解析一个原始 model_request 事件；缺少请求消息时保留可见归档载荷。 */
  function parseRequest(event) {
    const request = event?.data?.request;
    const classification = classify(request, event?.data?.purpose);
    const warnings = [];
    const blocks = [];
    if (!Array.isArray(request?.messages)) {
      warnings.push('请求没有有效的 messages 数组，归档载荷按原始 JSON 展示。');
      console.error('Context request messages are missing or invalid.');
      blocks.push(makeBlock('message', JSON.stringify(event), -1, 'request', '未解析 · 请求载荷'));
    } else {
      const firstUser = request.messages.findIndex(message => message?.role === 'user');
      const context = {firstUser, stage: classification.stage, warnings};
      request.messages.forEach((message, index) => blocks.push(...parseMessage(message, index, context)));
    }
    if (request && Object.prototype.hasOwnProperty.call(request, 'tools')) {
      const block = makeBlock('tools', JSON.stringify(request.tools), -1, 'tools');
      if (classification.stage !== 'action') block.rule = null;
      blocks.push(block);
    }
    const messageChars = blocks.filter(block => block.key !== 'tools' && block.key !== 'reasoning')
      .reduce((sum, block) => sum + block.chars, 0);
    const toolChars = blocks.filter(block => block.key === 'tools').reduce((sum, block) => sum + block.chars, 0);
    return {stage: classification.stage, stageLabel: classification.label, blocks, messageChars, toolChars, warnings};
  }

  /* 动作的中文名，查看器只有这一张：工具层下钻的标签和页面的动作请求行都用它。interact 按所在分组的类别取词，
   * 用内容 app（类别 app）是「使用」，在地点做事（类别 location）是「做」。search 与 assistant 用于动作请求与活动渲染。 */
  const ACTION_WORDS = {interact: {app: '使用', location: '做'}, travel: '出行', sleep: '睡觉', purchase: '购买',
    search: '搜索', assistant: '咨询'};

  /** @brief 动作在某个目标类别下的中文名；表里没有的动作或类别照原值显示。 */
  function actionWord(action, kind) {
    const word = ACTION_WORDS[action];
    if (word === undefined) return action;
    return typeof word === 'string' ? word : (word[kind] ?? action);
  }

  /** @brief 可用性短语：可用，或「不可用：」加环境给出的原因原文。 */
  function availability(row) {
    return row?.available ? '可用' : `不可用：${row?.reason ?? ''}`;
  }

  /** @brief 工具层下钻：每个目标一项，其后逐个列出该目标的动作（按分组的类别写中文名）与工具及可用性；
   * 目标类别、工具名和下钻正文保持原文。 */
  function toolItems(layer) {
    const items = [];
    if (isObject(layer?.gate)) {
      items.push({label: '工具层门禁 · gate', text: JSON.stringify(layer.gate, null, 2)});
    }
    for (const group of Array.isArray(layer?.groups) ? layer.groups : []) {
      for (const entry of group.targets) {
        const target = {...group.shared, ...entry, kind:group.kind};
        items.push({label:`${target.name}（${target.kind}）`, text:JSON.stringify(target, null, 2)});
        if (group.action !== null) {
          const action = {action:group.action, ...target};
          const word = actionWord(group.action, group.kind);
          const named = target.detail == null ? word : `${word} · ${target.detail}`;
          items.push({label:`${target.name} · ${named} · ${availability(target)}`,
            text:JSON.stringify(action, null, 2)});
        }
        for (const row of Array.isArray(target.tools) ? target.tools : []) {
          items.push({label:`${target.name} · ${row.tool} · ${availability(row)}`, text:JSON.stringify(row, null, 2)});
        }
      }
    }
    return items;
  }

  /** @brief 进度层下钻：每条记录一项，标签写时刻、类型与记录的主体（工具、发件人、订单、app、主题、目标或事务名称），
   * 正文是这条记录的原始 JSON。 */
  function progressItems(layer) {
    return (Array.isArray(layer?.events) ? layer.events : []).map(record => {
      const subject = record.tool ?? record.sender ?? record.subject ?? record.order ?? record.app ??
        record.topic ?? record.goal ?? record.errand ?? '';
      return {label: `${record.occurred_at} · ${record.type}${subject ? ' · ' + subject : ''}`,
        text: JSON.stringify(record, null, 2)};
    });
  }

  /** @brief 按层的真实字段给出下钻条目；只有工具层与进度层可下钻。 */
  function drillItems(block) {
    if (block?.interpretation !== 'layer') return [];
    if (block.key === 'tool') return toolItems(block.value);
    if (block.key === 'progress') return progressItems(block.value);
    return [];
  }

  /** @brief 比较稳定身份相同的完整正文，字符数量相同也不能代替内容相等。 */
  function comparison(before, after) {
    const block = after || before;
    let status = before ? 'removed' : 'added';
    if (before && after) status = before.text === after.text ? 'unchanged' : 'changed';
    return {id: block.id, key: block.key, label: block.label, status, before, after,
      delta: (after?.chars || 0) - (before?.chars || 0)};
  }

  /** @brief 按当前请求顺序显示对照，再列出已退出的内容块，保留前后完整切片。 */
  function compare(currentBlocks, previousBlocks) {
    const previous = new Map(previousBlocks.map(block => [block.id, block]));
    const currentIds = new Set(currentBlocks.map(block => block.id));
    const changes = currentBlocks.map(block => comparison(previous.get(block.id) || null, block));
    for (const block of previousBlocks) {
      if (!currentIds.has(block.id)) changes.push(comparison(block, null));
    }
    return changes;
  }

  Object.assign(ViewerContext, {parseRequest, classify, compare, drillItems, actionWord, rules});
}
