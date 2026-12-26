"""@brief 由规则版本绑定的固定仿真常数。"""

from types import MappingProxyType



RULES_VERSION = 14
#: 引擎自带的步行：保留的身份与名称，数据集的出行方式行不得使用；其余出行方式的数值都来自数据集。
WALKING_TRAVEL_METHOD_ID = "walking"
WALKING_TRAVEL_METHOD_NAME = "步行"
WALKING_METERS_PER_SECOND = 1.2
DELIVERY_METERS_PER_SECOND = 5.0
DELIVERY_PREP_SECONDS = 600
DELIVERY_FEE_FEN = 500
#: 零食与食品每件提供的千卡；只在商品真正收到时进账。
GOODS_ENERGY_KCAL = MappingProxyType({"snack": 200, "meal": 600})
#: 饮料与商品每次实际收货减少的放松需要。
GOODS_RELAXATION_RELIEF = 0.10
#: 厌倦存量的半衰期（秒）：36 小时。
TASTE_FATIGUE_HALF_LIFE_SECONDS = 36 * 3600
#: 习惯存量的半衰期（秒）：21 天。
TASTE_HABIT_HALF_LIFE_SECONDS = 21 * 86400
#: 每份加的厌倦量 φ，按重样厌倦度的档位。
TASTE_FATIGUE_PER_PORTION = MappingProxyType({"none": 0.0, "low": 0.75, "medium": 1.4, "high": 2.2})
#: 每份加的习惯量 α，按熟店依恋度的档位。
TASTE_HABIT_PER_PORTION = MappingProxyType({"none": 0.0, "low": 0.15, "medium": 0.3, "high": 0.6})
#: 品质权重 w(q)。
TASTE_QUALITY_WEIGHTS = MappingProxyType({"好": 1.0, "中": 0.5, "坏": -2.0})
#: 没有品质的一份（快递取件、即时电子履约、供餐的事）按这一档计。
TASTE_UNRATED_QUALITY = "中"
#: 这样东西那一行（商品行或供餐的事那一行）的系数 c。
TASTE_ITEM_COEFFICIENT = 1.0
#: 卖出商铺那一行的系数 c。
TASTE_STORE_COEFFICIENT = 0.5
#: 腻线：厌倦存量达到它就是腻。
TASTE_FATIGUE_LINE = 1.0
#: 顺口线：不腻而且习惯存量达到它就是顺口。
TASTE_FAMILIAR_LINE = 1.0
#: 吃到腻（这样东西或这家店）的一份加的放松需要。
PALATE_FATIGUE_RELAXATION = 0.06
#: 吃到顺口的一份减的放松需要。
PALATE_FAMILIAR_RELAXATION = 0.05
#: 执念存量的半衰期（秒）：10 天。
CRAVING_HALF_LIFE_SECONDS = 10 * 86400
#: 执念存量封顶：严格低于心痒线，确保平静无窗口时单靠累积不自动上头。
CRAVING_MAX_STOCK = 1.85
#: 心里惦记门槛线。
CRAVING_MIND_LINE = 1.0
#: 心痒难耐门槛线。
CRAVING_ITCH_LINE = 2.0
#: 临期售卖窗口激活视野（秒）：距截止不超过 7 天。
CRAVING_WINDOW_HORIZON_SECONDS = 7 * 86400
#: 线索脉冲增益系数 φ_i，按冲动敏感度四档。
CRAVING_CUE_GAIN = MappingProxyType({"none": 0.0, "low": 0.55, "medium": 1.0, "high": 1.6})
#: 预算阻力系数 λ_i，按冲动敏感度四档。
CRAVING_BUDGET_RESISTANCE = MappingProxyType({"none": 5.5, "low": 5.5, "medium": 3.2, "high": 1.0})
#: 单次搜索或个人助手浏览命中商品的线索脉冲。
CRAVING_SEARCH_PULSE = 0.35
#: 单次内容完播命中线索词的线索脉冲。
CRAVING_CONTENT_PULSE = 0.12
#: 烦闷情绪（放松需要）对执念存量的放大系数 β_r。
CRAVING_RELAXATION_BOOST = 0.35
#: 临期售卖窗口对执念存量的放大系数 β_u。
CRAVING_WINDOW_BOOST = 0.50
#: 心里惦记商品收货后的额外放松缓解。
CRAVING_MIND_RELIEF = 0.12
#: 心痒难耐商品收货后的额外放松缓解。
CRAVING_ITCH_RELIEF = 0.25
#: 错过售卖窗口截止时刻未购入时的一次性遗憾烦闷增量。
CRAVING_MISSED_RELAXATION = 0.15
MAP_MIN_NODES = 2
MAP_EDGE_LENGTH_M = (200, 2000)
#: 任何一次出行的用时上限，也是地图上任意两地在最差天气下必须走得到的时限。
TRAVEL_MAX_SECONDS = 86400
#: 五类天气及其对全部出行方式与外卖配送的速度系数。
WEATHER_FACTORS = {"sunny": 1.0, "cloudy": 1.0, "light_rain": 0.85, "heavy_rain": 0.7, "snow": 0.6}
#: 人物与导出所见五类天气中文标签。
WEATHER_LABELS = MappingProxyType({"sunny": "晴", "cloudy": "多云", "light_rain": "小雨", "heavy_rain": "大雨", "snow": "雪"})
#: 摄氏气温物理合理上下界与降雪日最低温上限阈值。
WEATHER_MIN_TEMP_C = -60.0
WEATHER_MAX_TEMP_C = 55.0
SNOW_MAX_MIN_TEMP_C = 2.0
#: 昼夜温度谷值与峰值锚点所在的本地整点小时。
TEMPERATURE_MIN_HOUR_LOCAL = 5
TEMPERATURE_MAX_HOUR_LOCAL = 15
PUSH_HOURS_LOCAL = range(8, 22)
PUSH_SUMMARY_MAX_CHARS = 200
#: 按需内容过滤每批确定性粗召回的最大候选条数。
CONTENT_FILTER_BATCH_SIZE = 12
#: 按需内容过滤整批淘汰后的最大重抽轮数（含首轮共至多 4 批）。
CONTENT_FILTER_MAX_REROLLS = 3
#: 休闲浏览模式下内容过滤返回并挂入活动队列的最大条数。
CONTENT_FILTER_QUEUE_MAX_ITEMS = 5
def MAP_EXTRA_EDGES(node_count: int) -> int:
    """@brief 返回生成图在树外加入的边数。"""
    return (node_count - 1) // 2
