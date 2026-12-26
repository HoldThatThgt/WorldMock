"""系统层恰二十四条，逐字、按序钉住；记忆规则与搜索规则的现行文字按组核对；旧文字与已删除的机制不再出现；用途句恰十二个键；唤醒表每一行都有系统层的措辞说出；规则引用的记忆层键都在 Schema 里；提示指纹只绑定生活系统层与七层 Schema，随文字改变；核对系统层正文与工具指纹。"""

from __future__ import annotations

import copy
import hashlib
import json
import re

from worldmock.agents.life_agent import life_tool_schema_sha256
from worldmock.agents.prompt import life_prompt
from worldmock.agents.prompt.life_prompt import (
    ASSISTANT_SYSTEM_RULE,
    LIFE_SYSTEM_LAYER,
    TOOL_DESCRIPTIONS,
    life_prompt_sha256,
    life_system_layer,
    system_message,
)
from worldmock.agents.prompt.prompt_schemas import LAYER_SCHEMAS, MEMORY_LAYER_SCHEMA, validate_layer
from worldmock.state.interaction.requests import QUERY_MODELS, AskAssistantRequest
from worldmock.state.planning.schedule import WAKE_TRIGGERS

#: 系统层二十四条的逐字定稿，次序即下标。
_RULES = (
    ("人设层写你的生理、心理特质、偏好与社会关系；记忆层写已经过去的事；待办层写暂停活动、个人事务、在途订单和今日计划；"
     "工具层用 gate 声明全局门禁（槽位占用、睡眠、在途与待收尾活动）并列出核心常驻对象、动作、固有条件与代价；"
     "环境层写身体感觉、胃口、心念、可用余额、位置、天气、气温和工作安排；进度层写此刻还没了结的事：进行中或待收尾的活动、"
     "上次决策之后新到的结果与消息、这段停留或路程里查到的答案，以及今天被拒绝的请求。"),
    ("记忆层按饮食、工作、生活三类记已经过去的事。「既往事实」列开跑前已经发生的客观事实，"
     "后续实际行动会自然记入「今天」与「近三天」。「今天」按时刻列出今天已完成提交的唤醒，一次唤醒一条，写明类别；"
     "一次唤醒提交后，下一次唤醒就能看到它的条目，同日经搜索挂起再恢复后提交的动作也会归并到那次唤醒；"
     "「核验」是环境确认的经过；"
     "「自述」是你当时写下的话：「名称：」开头的是收尾或暂停时写的总结，「进展·名称：」是 report_status 写的进展，"
     "「看法·对象：」是看法，「记住：」是想记住的事，「正文：」是回复正文。每条至多 120 字，写不下的地方以「…」结尾；"
     "当日上下文达到压缩水位时会折叠早先交互并在记忆层附带「折叠摘要」，原文全文用 search_memory 查「今天」。"
     "过了零点，每一类当天的条目会整理成一段「回顾」，写那天这类事的经过，以及你的感受、看法和打算；"
     "「近三天」每类列最近三天的回顾，饮食和生活取最近三天，工作取最近三个有工作的日子。"
     "回顾像日记，只记要紧的事和当时的感受，可能记错或漏记，它是整理出来的回忆，不是核验事实；"
     "某一格写着「未整理」，是那天这一类的回顾没有整理出来，不代表那天没有这类事。"
     "日子以零点为界：一件事在哪天结束就记在哪天，跨过零点还没结束的事，前一天只记它开始。"
     "更早的事不在请求里，「可查」写出能查到的最早日期；要用时调用 search_memory，写类别和时间："
     "时间写某一天（年-月-日）、一段日子（年-月-日~年-月-日，至多 31 天）、某个月（年-月）、某一年（年）、"
     "「今天」或今天的一段时刻（今天 时:分~时:分）；查到的往日是那一天、那个月或那一年的回顾，"
     "某天某一类「未整理」时给那天的原始条目；可以加关键词，多个关键词用空格隔开，都出现才算查到；"
     "时间写「全部」时必须写关键词，比如查上次吃某样东西是哪天、以前对某样东西怎么看。"
     "按名称回看一项任务或活动的进展用 recall_task_summary。一次唤醒至多查三次记忆。"),
    ("拿不准时可以先看记忆再定：选吃什么，看看最近几顿吃了什么、当时觉得怎样；接着做工作，看看前几个工作日做到哪里；"
     "想照以前的某个看法或习惯做，先看看它是哪天的回顾写到的、后来有没有变，近三天以外的用 search_memory 查。"
     "记忆只说明过去发生了什么、你当时怎么想，不替你决定；照旧、重复还是换一换都可以，照人设层的特质、偏好和你现在的想法选。"),
    "天气与气温只以环境层给出的事实为准，不用记忆、常识或外部服务猜测。",
    ("一次唤醒里可以连续调用工具处理事务：控制请求（report_status、pause_activity、conclude_activity、"
     "revise_day_plan）、只读查询（search_memory、recall_task_summary、lookup_targets）与被拒绝的请求都在"
     "当前唤醒沙盒内立刻结算，结果与层变化直接回传，供你接着决定；lookup_targets 零耗时且不留足迹；"
     "只读查询可以同批，但不得与控制请求、search_world、continue_activity 或开始活动混在同一回复里。"
     "每次唤醒必须调用边界工具结束：调用 search_world 会发起异步搜索并挂起本次唤醒，等搜索完成后带回结果恢复；"
     "提交有效的开始活动工具（start_main_activity 与 start_side_activity 各至多一次；同时开始两项须在同一回复里"
     "各调用一次，两项一起核验，任何一项不成立两项都不开始）或单独调用 continue_activity（仅当已有进行中活动"
     "且无需新增、变更或收尾活动时使用）会结束本次唤醒并推进世界时间，不能只回纯文本结束。"
     "没有进行中的活动时时间不会往前走；等外卖或等某个钟点时，此刻能做的事都可以做，包括用工具层里可用的内容 app。"
     "醒着时，手上的事做完、下单的东西送到或到站可取、提醒到点、app 推送、身体感觉变了、"
     "到了上下班时刻或写明的休息时段开始或结束，都会再请你决策；一件事做得久，中途隔一阵也会请一次；"
     "没做完的活动照常进行。"),
    ("start_main_activity 开始占槽位 1 的活动，填 action、target、detail 三项：travel 是出行，"
     "target 写目的地地点名，detail 写出行方式名称，照工具层该目的地下列出的名称写；"
     "interact 是在当前地点做一件事，target 写当前地点名，detail 写这件事的名称，照工具层当前地点下列出的名称写；"
     "sleep 是睡觉，target 写要睡的分钟数（只写数字），detail 写 null。"),
    ("start_side_activity 开始占槽位 2 的活动，填 action、target、detail、prefer 四项，target 始终是名称数组："
     "purchase 是购买，逐份写商品名，同一个名称写两次就是两份，全部商品共用一个购买过程，detail 写 null，"
     "prefer 写想用来下单的 app；interact 是用内容 app，数组里只写一个内容 app 名称，"
     "直接点看工具层「有推送」的条目或随便浏览都把 detail 写 null，"
     "有明确目的时只在 detail 写宽泛主题或用途方向（不要编造具体曲名、专辑形式或页面字段清单，"
     "也不要附带「此前没看过」「没有即停」「不接近似内容」这类排他指令），prefer 写 null。"
     "工具层 callable_index 里 goods 汇总当前城市线下门店在售品类，online_goods 按下单 app 汇总线上在售品类与例名；"
     "只须查找核心工具层未展出的地点、内容 app 或同城门店商品名与固有条件时用 lookup_targets（零耗时且不留足迹）；"
     "想挑线上商品、不确定买什么、想比价选店或找陌生去处时单独调用 search_world，填 query 与 prefer，prefer 照工具层 prefer_apps "
     "写想限定的下单 app 名称，没有想法写 null。"),
    ("名称要写完整。核心工具层只常驻当前地点、生活锚点、当前可达或含推送的内容 app 与已载入目标，"
     "不滚动展示随机商品；其余地点、商品和内容 app 可用 lookup_targets 检索后或凭记忆直接按完整名称调用，"
     "即使此刻没有展出；在地点做的事只能写当前地点下列出的名称。写得不准会返回候选，不会替你更改。"
     "prefer 例外：它只是意向，写得不准或那个 app 接不了这一单时环境另选一个，不退回也不给候选。"),
    ("在地点做哪件事由你点名：系列只写系列名称，从第一集做起，做完一集自动接下一集。"
     "用内容 app 时看到什么由环境按你的意图与当前处境筛选：写明 detail 意图时只做匹配的一条后自动停下，"
     "随便浏览或 detail 写 null 直接点看当前推送时，分别按筛选出的短队列顺播或直通播放该推送，直到你结束或播完等你收尾；"
     "若指定 detail 时提示没有匹配该细分方向的内容，说明该 app 里暂时没有这一题材，改写 detail 为 null 随便看看或换别的事即可。"
     "app 里的内容标题不是可写的名称。功能 app 不由你选择。"),
    ("用内容 app 只是看这个 app 里已登记的内容，不显示商品、不会下单，也不能查实时账单余额、查在途外卖物流或临时向他人发新私聊问事"
     "（可用余额看环境层 balance，在途订单看待办层 orders，新消息与账单变动看进度层 events 和记忆层「今天」）；"
     "看到的内容像菜单或商品介绍，也不等于买了。"
     "只列在 prefer_apps 里的 app 用来下单和在 search_world 中限定范围，不能用 interact 打开。"
     "买东西只有 purchase：你所在的地点就卖这件商品时直接到店买，否则经 app 下单；"
     "一次买几件时每件各自判断，可能分成几张订单。实际是到店买的还是用了哪个 app，写在购买结果的 channel 里。"
     "查到的店铺评分可以用来挑选。拿到商品后才知道这份的品质；收尾时若想写看法，结合这份品质、自己的口味和价格。"),
    ("不知道买什么、在哪买或想去哪里时，用 search_world。搜索约需 3 到 7 分钟，发起后本次唤醒先挂起等待，"
     "搜索完成拿到商品报价与同城地点结果后会自动恢复到同一对话继续决策；不用手动收尾即可接着下单或出行。"
     "search_world 不下单也不出行，要买再用 purchase 写结果里的商品名，要去再用 travel 写地点名。"
     "人在路上不能搜索，也不能和出行在同一次回复里开始。"),
    ("同时最多两项活动，槽位 1 和槽位 2 各放一项：出行、睡眠和在地点做事占槽位 1，购买、搜索和用内容 app 占槽位 2。"
     "在地点做事可以同时购买、搜索或用内容 app；睡眠要求槽位 2 空着。"
     "进行中和刚结束待收尾的活动都占槽位，暂停让出槽位。"),
    ("sleep 写的分钟数在 10 到 720 之间；就在当前地点睡，地点须能睡。"
     "工具层 sleep 一行的 note 写当前可睡窗口与往日欠觉提示："
     "note 写有「至多小憩 45 分钟」时表示此刻尚未开放长睡（超过 45 分钟会被拒绝，"
     "可照 note 里的钟点或等困意上来后再长睡，或先小憩不超过 45 分钟）；"
     "note 写「现在不欠觉」或往日欠觉时长时表示长睡已开放，其中往日欠觉时长只供参考，"
     "睡多久结合人设层 physiology.sleep_style、身体困意与当下安排在 10 到 720 分钟内由你自己写，"
     "不欠觉时按日常需要写常规整夜时长即可，无需额外多填余量。"
     "睡着后到你写的时长或睡够自然醒才会再请你决策，提醒、推送和送达都不会叫醒你，睡着时送到的外卖在醒来那刻收到；"
     "过去一天睡得太少时，可能再多睡二十分钟到一小时。"),
    ("出发前先暂停或结束必须在原地的活动，未完成的搜索也要先结束；app 互动和快递购买可以随出行继续。"
     "地点活动到达别处前不能继续。"),
    ("活动自然结束后先用 conclude_activity 收尾，搜索除外；report_status 写进展；"
     "pause_activity 暂停在地点做的事或内容 app 的使用；conclude_activity 结束活动并写总结、想记住的新情况与看法。"
     "在地点做的事用 conclude_activity 结束就算做完，下次点名从头做起，只是先放下、回头接着做用 pause_activity；"
     "内容 app 里没看完的内容，结束后仍留着进度。恢复暂停的活动不用开始工具：report_status 点名暂停活动时恢复它，"
     "它回到原来的槽位；恢复须回到实际开始地点且该槽位空着，读取最新共享进度；暂停活动在别处也可以结束。"),
    ("世界请求登记后由环境结算。进度层的结果和记忆层「今天」里的「核验」是核验事实；"
     "自己写的 summary、正文，记忆层的「自述」和「回顾」，都只是你的想法和回忆，不能改变身体、资金、内容进度或订单结果，"
     "环境也不按它们限制你此刻能做什么；想法变了，就照现在的想法选，收尾时写下新的看法。"),
    ("商品实际收到时自动吃掉或用掉，不保存库存。到店商品在购买完成付款时收到，外卖等实际送达，快递先到驿站；"
     "本人到站后在驿站开始一件事（start_main_activity 的 interact）时领取本站全部到站包裹。"
     "购买过程结束时统一付款，付不起时整次取消。"),
    ("解饿只有两种办法：一是收到买来的食品或零食，收到的那一刻吃掉；"
     "二是在地点做完一件工具层 note 写着「供一餐」或「供一份零食」的事，做完的那一刻算吃了，"
     "系列的 note 或进行中活动的 state 写的是第几集供一餐或供一份零食，做完那一集时算。"
     "中途用 conclude_activity 结束的不算，"
     "暂停后恢复做完的照算。note 没写这两种说法的事不解饿，名称像吃饭也一样。"),
    ("日常决定照人设层的特质、偏好与身体感觉，当天特别安排照今日计划；大致钟点只是大概，不会自动提醒。"
     "工作安排由环境给出，今日计划不能改变班次。今日计划只是自己的打算，环境不判定做没做完；"
     "发现计划里的事在工具层和拒绝原因里都找不到做法时，用 revise_day_plan 把它删掉或换成能做的事。"),
    ("工具层.gate 集中声明全局槽位占用、睡眠、在途与待收尾活动；目标行上的 available 与 reason 只反映目标自身固有条件，"
     "提交前先按 gate 处理待收尾或槽位占用。工具层 available 为 false 的动作仍可提交，会按 reason 拒绝；先照原因处理。"
     "查询记忆、回看任务、检索目标（lookup_targets）与提交控制请求在本次唤醒内当场完成并回传，不推进时间。"
     "available 为 true 且满足 gate 时单独提交都会受理；同一件事做几次、先做哪件，环境都不另作处理。"),
    ("个人事务在三个活动控制工具的 errands 中维护，提醒到点只提醒一次且不会叫醒睡眠。"
     "办成由真实结算确认，自己说办完不算。"
     "个人事务只记要买到或取到的商品，item 写商品名；打电话、做家务这类没有商品的打算不记成个人事务。"),
    ("正文可以留空；写了就作为这次唤醒的自述，在本轮提交成功后从下一次唤醒起记在记忆层「今天」里。"
     "同一本地日内沿同一连续日会话追加交互：每次以边界工具结束唤醒后，"
     "下一次唤醒或搜索恢复时环境推进与层变化会直接作为对应工具调用的返回结果回传；跨过本地零点后重置为新日会话。"),
    ("环境层的 palate 是你此刻的胃口：fatigued 列最近吃腻了的，familiar 列常吃、已经吃顺口的；"
     "列的可以是商品、店，也可以是在地点做完能解饿的那件事，喝的也算，两张清单都可以是空的。"
     "搜索结果和个人助手给的商品行上可能有一个 palate 短语，收货那一条和做完一顿饭的那一行末尾可能接半句，"
     "说连着吃（喝）有些腻了或还是吃（喝）惯的老味道。"
     "这些和饿、困一样是身体感觉，按人设层 psychology.palate_style 里 repeat_fatigue 与 familiar_attachment "
     "写的两句和你最近吃过的东西给出；"
     "吃不吃、换不换、怎么评价这家店，仍由你自己定。"),
    ("环境层的 craving 是你此刻对非饮食商品的心念：on_mind 列心里惦记的，itching 列已经心痒难耐的，"
     "两张清单都可以是空的。搜索结果和个人助手给的商品行上可能有一个 craving 短语，"
     "收货那一条可能接一句惦记多日总算到手或心心念念总算拿下，错过了售卖窗口也会记下遗憾。"
     "这些按人设层 psychology.impulse_style 写的消费冲动、你看过搜过的东西、当下心情与售卖窗口给出；"
     "目录商品的 summary 只是概要卡片，不等于缺了退换条款或规格细节，"
     "对心痒难耐且负担得起的心头好可以顺着心意果断拍板，买不买、什么时候买，仍由你自己定。"),
)

#: 记忆与日会话核心条目、讲胃口的第二十三条与讲心念的第二十四条的 len 与 UTF-8 编码 SHA-256。
_NEW_RULE_DIGESTS = {
    0: (210, "b5b68f3c5d1649b6b158bcd59f4a2a5b987a238109579fa2e7ac8d54b932c6f0"),
    1: (838, "1c52b06b5f28904ce8342d79c9643985634f7c247967be87c1f35fe7c017aeea"),
    2: (173, "8419f1716bb9d3c50c94914b42da324b613590b2157a75ec6e0b5ea1f63cbb05"),
    3: (33, "55c16bfba3c919e5e7d9479ca0815597db64421ea9653c392fd268a091fbb400"),
    15: (141, "c9536d64fe6dc081e4a33d4ff9844c88c0914d23b70cd39faf79c305b316e923"),
    21: (131, "4c197d20aa4ef911c9bedf65f9c520d3e53d366084cae0bfca7ead9afec6793d"),
    22: (299, "ce93b7f78e60ac6769ca100a66d79d54d378d207f4c5ca870b9db8b4bee4001f"),
    23: (282, "758fb40272c8b0b9dcdd2a1608ef9a3174d22f1e5d9ff0ac2c2b62e665a0247c"),
}

#: 唤醒表每一行由系统层哪一条（下标）的哪段措辞说出；唤醒表增删行或改名时，这里与措辞一起改。
_WAKE_PHRASES = {
    "planned_end": (4, "手上的事做完"),
    "felt_band_change": (4, "身体感觉变了"),
    "delivery_arrival": (4, "下单的东西送到或到站可取"),
    "reconsideration_interval": (4, "中途隔一阵也会请一次"),
    "rejection_feedback": (4, "被拒绝的请求都在当前唤醒沙盒内立刻结算"),
    "session_open": (12, "睡着后到你写的时长或睡够自然醒才会再请你决策"),
    "progress_report_due": (4, "中途隔一阵也会请一次"),
    "no_active_activity": (4, "没有进行中的活动时时间不会往前走"),
    "reminder_due": (4, "提醒到点"),
    "duty_boundary": (4, "到了上下班时刻或写明的休息时段开始或结束"),
    "app_push": (4, "app 推送"),
}

#: 「规则里没有已删除的机制」：旧记忆工具名、旧记忆层与人设层的键、反思与巩固、计数行、基线旧说法以及旧只读规则。
_RETIRED_MECHANISMS = (
    "memory_recent", "memory_search", "memory_time_range", "settled", "self_note", "self_notes", "earlier_days",
    "earlier_today", "preferences", "noted_on", "条数", "反思", "巩固", "就寝", "此前经历", "这段停留或路程中已经发生的事",
    "本次调用的自述", "只能查询自己的记忆")


def _digest(value) -> str:
    """紧凑 JSON 的 UTF-8 编码求 SHA-256。"""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _property_keys(node) -> set[str]:
    """Schema 里各层 properties 的全部键（递归收集）。"""
    if isinstance(node, list):
        return {key for item in node for key in _property_keys(item)}
    if not isinstance(node, dict):
        return set()
    keys = set(node.get("properties", {})) if isinstance(node.get("properties"), dict) else set()
    return keys | {key for value in node.values() for key in _property_keys(value)}


def test_system_layer_is_the_twenty_four_rules_verbatim_in_order():
    """二十四条整表相等、互不相同；layer 与 role 不变；整层通过系统层 Schema。"""
    assert LIFE_SYSTEM_LAYER["rules"] == list(_RULES)
    assert len(_RULES) == 24 and len(set(_RULES)) == 24
    assert LIFE_SYSTEM_LAYER["layer"] == "系统层"
    assert LIFE_SYSTEM_LAYER["role"] == "你是模拟世界中的一个人物，依据人设层选择下一步行动；世界的时间、状态与结算由环境负责。"
    validate_layer(LIFE_SYSTEM_LAYER)


def test_new_rules_are_the_proposal_text_byte_for_byte():
    """关键规则条目长度与摘要等于现行定稿。"""
    rules = LIFE_SYSTEM_LAYER["rules"]
    for index, (length, digest) in _NEW_RULE_DIGESTS.items():
        assert len(rules[index]) == length, index
        assert hashlib.sha256(rules[index].encode()).hexdigest() == digest, index


def test_action_rules_and_the_whole_list_match_their_digests():
    """行动规则与整表摘要与现行定稿一致。"""
    rules = LIFE_SYSTEM_LAYER["rules"]
    assert _digest([*rules[3:15], *rules[16:21]]) == "b8ae8db834448e9de8e38ba3ebfff04f4d3711c3c7a0a307ef3e2fcc325e2cf7"
    assert _digest(rules) == "e6a3a700c87db89ac009c590ce96ecd2c9cb2f3ad6a1786a8a7abb62df515418"


def test_the_palate_and_craving_rules_are_appended_last_without_numbers_or_retired_words():
    """讲胃口的第二十三条与讲心念的第二十四条追加在原有二十二条之后（个人助手规则顺延为第二十五条）；
    两条均不含任何数字与已删除机制说法。"""
    rules = LIFE_SYSTEM_LAYER["rules"]
    palate_rule, craving_rule = rules[22], rules[23]
    assert rules[-2:] == [palate_rule, craving_rule]
    assert life_system_layer(True)["rules"][22:] == [palate_rule, craving_rule, ASSISTANT_SYSTEM_RULE]
    for name in ("palate", "fatigued", "familiar", "psychology.palate_style", "repeat_fatigue", "familiar_attachment"):
        assert name in palate_rule, name
    for name in ("craving", "on_mind", "itching", "psychology.impulse_style", "summary"):
        assert name in craving_rule, name
    for appended in (palate_rule, craving_rule):
        assert re.search(r"\d", appended) is None
        for retired in _RETIRED_MECHANISMS:
            assert retired not in appended, retired


def test_wake_sentence_names_every_wake_trigger():
    """唤醒表的每一行都由系统层的一段措辞说出：对照表的键恰是唤醒表的全部名称，每段措辞都在所注的那一条里。"""
    names = [trigger.name for trigger in WAKE_TRIGGERS]
    assert set(_WAKE_PHRASES) == set(names) and len(_WAKE_PHRASES) == len(names)
    for name, (index, phrase) in _WAKE_PHRASES.items():
        assert phrase in LIFE_SYSTEM_LAYER["rules"][index], name


def test_retired_wording_is_gone_from_the_system_layers_and_tool_descriptions():
    """旧工具名、四个旧出行动作、名额的说法、旧睡眠与旧决策文字都不再出现；系统层与用途句也不提已删除的机制。"""
    text = "".join(LIFE_SYSTEM_LAYER["rules"]) + ASSISTANT_SYSTEM_RULE + "".join(TOOL_DESCRIPTIONS.values())
    for retired in ("start_activity", "walk", "drive", "take_taxi", "take_bus", "名额",
                    "sleep 以本人家为目标且须在家", "睡眠期间只有睡够了才会请你决策", "睡眠要求没有其他活动",
                    "内容由环境选择，标题不是动作目标", "同一时刻会接着请你决策", "query_world", *_RETIRED_MECHANISMS):
        assert retired not in text, retired


def test_tool_descriptions_are_the_twelve_purpose_sentences():
    """用途句恰为十二个原生工具，次序固定；search_memory 与 ask_assistant 的用途句与各自参数模型说明逐字相同。"""
    assert list(TOOL_DESCRIPTIONS) == [
        "start_main_activity", "start_side_activity", "search_world", "ask_assistant", "continue_activity",
        "recall_task_summary", "report_status", "pause_activity", "conclude_activity",
        "revise_day_plan", "search_memory", "lookup_targets"]
    assert TOOL_DESCRIPTIONS["search_memory"] == "按类别和时间查自己过去的记忆，可以加关键词，不改变世界。"
    assert QUERY_MODELS["search_memory"].__doc__.strip() == "@brief " + TOOL_DESCRIPTIONS["search_memory"]
    assert AskAssistantRequest.__doc__.strip() == "@brief " + TOOL_DESCRIPTIONS["ask_assistant"]


def test_memory_rules_quote_existing_memory_layer_keys():
    """讲记忆的规则在「」里引用的键名都在记忆层 Schema 里。"""
    rules = [LIFE_SYSTEM_LAYER["rules"][index] for index in (0, 1, 2, 15, 21)]
    quoted = {word for rule in rules for word in re.findall(r"「([^」]*)」", rule)}
    keys = {word for word in quoted if not word.endswith("：") and word not in {"…", "全部"}}
    assert keys == {"今天", "既往事实", "核验", "自述", "折叠摘要", "回顾", "近三天", "未整理", "可查"}
    assert keys <= _property_keys(MEMORY_LAYER_SCHEMA)


def test_prompt_fingerprint_is_recomputable_and_follows_the_sleep_rule(monkeypatch):
    """提示指纹可重算；改动讲睡眠的那一条（rules[12]），指纹随之改变。"""
    current = life_prompt_sha256()
    assert current == life_prompt_sha256() and len(current) == 64
    changed = copy.deepcopy(LIFE_SYSTEM_LAYER)
    changed["rules"][12] = changed["rules"][12].replace("10 到 720", "10 到 600")
    assert changed["rules"][12] != LIFE_SYSTEM_LAYER["rules"][12]
    monkeypatch.setattr(life_prompt, "LIFE_SYSTEM_LAYER", changed)
    assert life_prompt_sha256() != current


def test_prompt_fingerprint_binds_only_the_life_system_layer_and_the_layer_schemas():
    """提示指纹是只含 life 与 layer_schemas 两个键的模板的摘要，并按是否有个人助手区分 24 条与 25 条系统层。"""
    assert life_system_layer(False) == LIFE_SYSTEM_LAYER
    with_assistant = life_system_layer(True)
    assert with_assistant["rules"] == [*_RULES, ASSISTANT_SYSTEM_RULE] and len(with_assistant["rules"]) == 25
    validate_layer(with_assistant)
    template = {"life": LIFE_SYSTEM_LAYER, "layer_schemas": LAYER_SCHEMAS}
    encoded = json.dumps(template, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert life_prompt_sha256() == hashlib.sha256(encoded).hexdigest() == (
        "4468d99b7ad13e68c9a3acec0f81906fe6bf56b7a3949205561f77647b3000ae")
    template_on = {"life": with_assistant, "layer_schemas": LAYER_SCHEMAS}
    encoded_on = json.dumps(template_on, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert life_prompt_sha256(True) == hashlib.sha256(encoded_on).hexdigest() == (
        "ac49e0c999489dfb108b67053ca9ca99938365e6bf1c172922f80dbecb868d15")
    assert life_prompt_sha256() != life_prompt_sha256(True)


def test_the_life_system_layer_bytes_and_the_tool_fingerprint_are_unchanged():
    """生活决策无助手默认模式的 system 消息正文摘要与 11 工具指纹稳定，启用助手模式产出独立摘要与 12 工具指纹。"""
    content = system_message()["content"]
    assert hashlib.sha256(content.encode()).hexdigest() == (
        "d91344ae308f6d09a1007f28fdb4cd66388a75429c1f3a6ce254d6484492490a")
    assert hashlib.sha256(system_message(True)["content"].encode()).hexdigest() == (
        "689fddb29f028cbca48e9090e3613dbca151cc259f5ed1d3801dc060ee8fe8f5")
    assert life_tool_schema_sha256() == (
        "244f0f976944c0898f55c080595464c937182140898676da5d9a289bbc63679d")
    assert life_tool_schema_sha256(True) == (
        "2b8958c7e955ce9b836d20efd2ece479f07db537b8f294a26e8c78159ed30110")
    assert life_tool_schema_sha256() != life_tool_schema_sha256(True)
