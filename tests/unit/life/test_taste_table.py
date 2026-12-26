"""口味规则的含义核对：每一档的说法（连吃几天后腻、歇多久好、吃几回算常吃、连着几份坏才掉）、三类人、稳定下来的
节奏、品质权重、商铺行与在家天天吃同一顿，按规格「含义核对：精确场景」逐格断言
（docs/design/02-exchange-engine.md「吃腻与吃顺口」）。

每一份都经真实写路径 settle_portion 吃下，经 stocks_at 与 taste_feeling 读出；人物状态与人设口味直接构造。
时刻约定：第 d 天 hh:mm 是 T0 + (d − 1) × 86400 + hh × 3600 + mm × 60；一顿饭是第 d 天 12:00 吃下的一份；「第 d 天
中午腻」指 12:00 这一天的一份吃下去之前；「当晚」是 18:00；存量写到小数点后四位，用 abs=1e-4 比较。
"""

from statistics import NormalDist

import pytest

from worldmock.configuration.inputs.models import PsychologyDrivesConfig
from worldmock.exchange_engine.commerce.operators import goods_quality
from worldmock.exchange_engine.commerce.taste import TasteStocks, taste_feeling
from worldmock.exchange_engine.definitions.constants import TASTE_QUALITY_WEIGHTS
from worldmock.simulation_engine.body.palate import Portion, settle_portion, stocks_at
from worldmock.state.world.agent import AgentState, BodyState

#: 2026-01-01 00:00 UTC。
T0 = 1_767_225_600
#: 天天点的那一样东西（商品行）。
DISH = "beef-noodles"
#: 在家天天做的那一顿（供餐的事那一行）。
HOME_MEAL = "home-dinner"
#: 换着样买的那家店。
STORE = "store"


def at(day: int, hour: int = 12, minute: int = 0, second: int = 0) -> int:
    """第 day 天 hour:minute:second 的纪元秒。"""
    return T0 + (day - 1) * 86400 + hour * 3600 + minute * 60 + second


class Diner:
    """一位人物：经 settle_portion 吃下一份，经 stocks_at 与 taste_feeling 读口味表的一行。"""

    def __init__(self, repeat_fatigue: str, familiar_attachment: str):
        """两个口味档位；身体各项取合法值，放松需要从 0.5 起，口味表为空。"""
        self.tastes = PsychologyDrivesConfig(
            social_need_growth_per_hour=0.05,
            repeat_fatigue=repeat_fatigue,
            familiar_attachment=familiar_attachment,
            impulse_sensitivity="none",
        )
        body = BodyState(energy_kcal=1200.0, sleep_pressure=0.2, sleep_deficit_hours=0.0, sleep_need_hours=8.0,
                         chronotype_midsleep=3.5, social_need=0.3, relaxation_need=0.5,
                         social_need_growth_per_hour=0.05)
        self.agent = AgentState(agent_id=1, name="测试人物", location_id="home", balance_account_id="agent:1",
                                body=body, body_settled_at=0, next_decision_at=0)

    def eat(self, when: int, quality: str | None = "好", kind: str = "goods", key: str = DISH,
            store_id: str | None = None) -> dict | None:
        """在 when 吃下一份，返回这一份的胃口结论证据。"""
        portion = Portion(kind=kind, key=key, store_id=store_id, quality=quality)
        self.agent, evidence, _ = settle_portion(self.agent, self.tastes, portion, when)
        return evidence

    def verdict(self, when: int, quality: str | None = "好", key: str = DISH,
                store_id: str | None = None) -> str | None:
        """在 when 吃下一份商品，返回这一份的胃口结论。"""
        evidence = self.eat(when, quality, "goods", key, store_id)
        return None if evidence is None else evidence["verdict"]

    def stocks(self, when: int, kind: str = "goods", key: str = DISH) -> TasteStocks:
        """那一行在 when 换算出的两个存量。"""
        return stocks_at(getattr(self.agent.taste_table, kind).get(key), when)

    def feeling(self, when: int, kind: str = "goods", key: str = DISH) -> str | None:
        """那一行在 when 的感觉。"""
        return taste_feeling(self.stocks(when, kind, key))


def tired(diner: Diner, when: int, fatigue: float, expected: bool) -> None:
    """断言 when 那一刻的厌倦存量（四位小数）与腻不腻。"""
    assert diner.stocks(when).fatigue == pytest.approx(fatigue, abs=1e-4)
    assert (diner.feeling(when) == "fatigued") is expected


def used(diner: Diner, when: int, habit: float, expected: bool, kind: str = "goods", key: str = DISH) -> None:
    """断言 when 那一刻的习惯存量（四位小数）与顺不顺口。"""
    assert diner.stocks(when, kind, key).habit == pytest.approx(habit, abs=1e-4)
    assert (diner.feeling(when, kind, key) == "familiar") is expected


def tired_until(diner: Diner, day: int, hour: int, minute: int, second: int) -> None:
    """腻到第 day 天 hour:minute:second 为止：那一秒还腻，下一秒不腻。"""
    assert diner.feeling(at(day, hour, minute, second)) == "fatigued"
    assert diner.feeling(at(day, hour, minute, second) + 1) is None


def _repeat_none() -> None:
    """none：天天吃也不腻；第 1 至 30 天每天 12:00 吃前与 18:00 厌倦存量都是 0.0。"""
    diner = Diner("none", "none")
    for day in range(1, 31):
        tired(diner, at(day), 0.0, False)
        diner.eat(at(day))
        tired(diner, at(day, 18), 0.0, False)


def _repeat_low() -> None:
    """low：连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好。"""
    once = Diner("low", "none")
    once.eat(at(1))
    tired(once, at(1, 18), 0.6682, False)
    twice = Diner("low", "none")
    twice.eat(at(1))
    tired(twice, at(2), 0.4725, False)
    twice.eat(at(2))
    for hour, fatigue, expected in ((18, 1.0891, True), (22, 1.0084, True), (23, 0.9891, False)):
        tired(twice, at(2, hour), fatigue, expected)
    tired(twice, at(3), 0.7701, False)
    tired_until(twice, 2, 22, 25, 58)
    four = Diner("low", "none")
    four.eat(at(1))
    for day, fatigue in ((2, 0.4725), (3, 0.7701), (4, 0.9576)):
        tired(four, at(day), fatigue, False)
        four.eat(at(day))
    tired(four, at(5), 1.0757, True)
    tired(four, at(6), 0.6777, False)
    tired_until(four, 5, 15, 47, 28)


def _repeat_medium() -> None:
    """medium：吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好。"""
    diner = Diner("medium", "none")
    diner.eat(at(1))
    tired(diner, at(1, 18), 1.2473, True)
    tired(diner, at(2), 0.8819, False)
    tired_until(diner, 2, 5, 28, 31)
    diner.eat(at(2))
    tired(diner, at(3), 1.4375, True)
    tired(diner, at(4), 0.9056, False)
    tired_until(diner, 4, 6, 50, 58)


def _repeat_high() -> None:
    """high：吃一顿，第二天还腻；连吃两天，后面两天都腻。"""
    once = Diner("high", "none")
    once.eat(at(1))
    tired(once, at(2), 1.3859, True)
    tired(once, at(3), 0.8731, False)
    tired_until(once, 3, 4, 57, 0)
    twice = Diner("high", "none")
    twice.eat(at(1))
    twice.eat(at(2))
    for day, fatigue, expected in ((3, 2.2590, True), (4, 1.4231, True), (5, 0.8965, False)):
        tired(twice, at(day), fatigue, expected)
    tired_until(twice, 5, 6, 19, 27)


@pytest.mark.parametrize("level", ["none", "low", "medium", "high"])
def test_repeat_fatigue_meaning_per_level(level):
    """「重样厌倦度」表的每一行：熟店依恋度 none，每份品质好，商品行，没有商铺；含腻到几点。"""
    {"none": _repeat_none, "low": _repeat_low, "medium": _repeat_medium, "high": _repeat_high}[level]()


def _habits_after(level: str, days, quality: str | None = "好", kind: str = "goods",
                  key: str = DISH) -> tuple[Diner, list[float], list[bool]]:
    """重样厌倦度 none 的人在 days 每天 12:00 各吃一份，返回人物、每份吃下之后那一刻的习惯存量与那一刻顺不顺口。"""
    diner, habits, familiar = Diner("none", level), [], []
    for day in days:
        diner.eat(at(day), quality, kind, key)
        habits.append(diner.stocks(at(day), kind, key).habit)
        familiar.append(diner.feeling(at(day), kind, key) == "familiar")
    return diner, habits, familiar


def _after(habits: list[float], familiar: list[bool], portion: int, habit: float, expected: bool) -> None:
    """第 portion 份吃下之后那一刻的习惯存量（四位小数）与顺不顺口。"""
    assert habits[portion - 1] == pytest.approx(habit, abs=1e-4)
    assert familiar[portion - 1] is expected


def _attachment_none() -> None:
    """none：吃多少回都不算常吃的；每天一份、60 天，习惯存量始终是 0.0。"""
    diner = Diner("none", "none")
    for day in range(1, 61):
        diner.eat(at(day))
        assert diner.stocks(at(day)).habit == 0.0
        assert diner.feeling(at(day)) is None


def _attachment_low() -> None:
    """low：一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成。"""
    _, habits, familiar = _habits_after("low", range(1, 9))
    _after(habits, familiar, 7, 0.9531, False)
    _after(habits, familiar, 8, 1.0721, True)
    _, habits, familiar = _habits_after("low", range(1, 18, 2))
    _after(habits, familiar, 8, 0.9634, False)
    _after(habits, familiar, 9, 1.0518, True)
    _, habits, familiar = _habits_after("low", range(1, 1 + 7 * 60, 7))
    assert len(habits) == 60 and all(habit < 1 for habit in habits) and not any(familiar)
    assert max(habits) == pytest.approx(0.7271, abs=1e-4)


def _attachment_medium() -> None:
    """medium：每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月。"""
    _, habits, familiar = _habits_after("medium", range(1, 5))
    _after(habits, familiar, 3, 0.8711, False)
    _after(habits, familiar, 4, 1.1428, True)
    ten, habits, _ = _habits_after("medium", range(1, 11))
    assert habits[-1] == pytest.approx(2.5976, abs=1e-4)
    used(ten, at(38), 1.0308, True)
    used(ten, at(39), 0.9974, False)


def _attachment_high() -> None:
    """high：品质好的吃上两回就认准；连吃十天后停下，大约还记五十天。"""
    _, habits, familiar = _habits_after("high", range(1, 3))
    _after(habits, familiar, 1, 0.6, False)
    _after(habits, familiar, 2, 1.1805, True)
    ten, habits, _ = _habits_after("high", range(1, 11))
    assert habits[-1] == pytest.approx(5.1951, abs=1e-4)
    used(ten, at(59), 1.0308, True)
    used(ten, at(60), 0.9974, False)


@pytest.mark.parametrize("level", ["none", "low", "medium", "high"])
def test_familiar_attachment_meaning_per_level(level):
    """「熟店依恋度」表的每一行：重样厌倦度 none，每份品质好，商品行，没有商铺；「之后」是吃下那一份之后那一刻。"""
    {"none": _attachment_none, "low": _attachment_low, "medium": _attachment_medium,
     "high": _attachment_high}[level]()


def test_three_archetypes_eating_lunch_every_day():
    """每天 12:00 点同一份午饭、每份品质好：死忠守旧客第 1、2 天没有结论、第 3 至 30 天顺口、从不腻；日常轮换客第
    1、2 天没有结论，第 3 天中午腻，歇一天后第 4 天中午不腻也不顺口，这一天的一份没有结论；喜新尝鲜客第 1 天没有结论、
    第 2 至 30 天腻，习惯存量始终是 0.0。"""
    loyal = Diner("none", "high")
    verdicts = []
    for day in range(1, 31):
        verdicts.append(loyal.verdict(at(day)))
        assert loyal.stocks(at(day)).fatigue == loyal.stocks(at(day, 18)).fatigue == 0.0
    assert verdicts == [None, None] + ["familiar"] * 28
    rotator = Diner("medium", "medium")
    assert [rotator.verdict(at(1)), rotator.verdict(at(2))] == [None, None]
    third, fourth = rotator.stocks(at(3)), rotator.stocks(at(4))
    assert (third.fatigue, third.habit) == (pytest.approx(1.4375, abs=1e-4), pytest.approx(0.5711, abs=1e-4))
    assert rotator.feeling(at(3)) == "fatigued"
    assert (fourth.fatigue, fourth.habit) == (pytest.approx(0.9056, abs=1e-4), pytest.approx(0.5526, abs=1e-4))
    assert rotator.feeling(at(4)) is None
    assert rotator.verdict(at(4)) is None
    novelty = Diner("high", "none")
    verdicts = []
    for day in range(1, 31):
        verdicts.append(novelty.verdict(at(day)))
        assert novelty.stocks(at(day)).habit == 0.0
    assert verdicts == [None] + ["fatigued"] * 29


#: 每三天吃一回的日子：第 1、4、7、……、58 天。
EVERY_THIRD_DAY = tuple(range(1, 59, 3))
#: 日常轮换客每三天吃一回时顺口的日子：{吃的那天 + 2：吃的那天不早于第 13 天} 与 {吃的那天：不早于第 16 天} 的并。
ROTATOR_FAMILIAR = {day + 2 for day in EVERY_THIRD_DAY if day >= 13} | {day for day in EVERY_THIRD_DAY if day >= 16}


def _every_third_day(repeat_fatigue: str, familiar_attachment: str) -> dict[int, str | None]:
    """每三天 12:00 吃一回、第 1 至 60 天每天 12:00 检查（吃的那天在吃之前），返回每天的感觉。"""
    diner, feelings = Diner(repeat_fatigue, familiar_attachment), {}
    for day in range(1, 61):
        feelings[day] = diner.feeling(at(day))
        if day in EVERY_THIRD_DAY:
            diner.eat(at(day))
    return feelings


def _days(feelings: dict[int, str | None], feeling: str) -> set[int]:
    """感觉是 feeling 的日子。"""
    return {day for day, value in feelings.items() if value == feeling}


def test_rotator_every_third_day_alternates_after_four_to_five_weeks():
    """日常轮换客每三天吃一回：腻的日子恰是吃过之后的第二天（从第 4 天那一份起）；顺口的日子恰是 {吃的那天 + 2：吃的那天
    不早于第 13 天} 与 {吃的那天：不早于第 16 天} 的并；第 28 至 58 天每个吃的那天起三天依次是顺口、腻、顺口。"""
    feelings = _every_third_day("medium", "medium")
    assert _days(feelings, "fatigued") == set(range(5, 60, 3))
    assert _days(feelings, "familiar") == ROTATOR_FAMILIAR
    assert sorted(ROTATOR_FAMILIAR)[:4] == [15, 16, 18, 19] and sorted(ROTATOR_FAMILIAR)[-3:] == [57, 58, 60]
    for day in (day for day in EVERY_THIRD_DAY if day >= 28):
        assert (feelings[day], feelings[day + 1], feelings[day + 2]) == ("familiar", "fatigued", "familiar")


def test_one_meal_series_sends_the_three_archetypes_opposite_ways():
    """同一串每三天一回、60 天的进食：死忠守旧客从不腻、第 5 至 60 天天天顺口；日常轮换客先腻（第 5 天）后回馋（第 15
    天）；喜新尝鲜客第 2 天以及每个吃的那天（不早于第 4 天）之后的两天都腻，从不顺口。"""
    loyal = _every_third_day("none", "high")
    assert (_days(loyal, "fatigued"), _days(loyal, "familiar")) == (set(), set(range(5, 61)))
    rotator = _every_third_day("medium", "medium")
    assert (_days(rotator, "fatigued"), _days(rotator, "familiar")) == (set(range(5, 60, 3)), ROTATOR_FAMILIAR)
    assert min(_days(rotator, "fatigued")) < min(_days(rotator, "familiar")) == 15
    novelty = _every_third_day("high", "none")
    after = {day + offset for day in EVERY_THIRD_DAY if day >= 4 for offset in (1, 2)}
    assert (_days(novelty, "fatigued"), _days(novelty, "familiar")) == ({2} | after, set())


@pytest.mark.parametrize(("level", "eaten"), [
    ("low", [1, 2, 3, 4, 6, 7, 9, 10, 12, 13, 15, 16, 18, 19, 21, 22, 24, 25, 27, 28, 30]),
    ("medium", [1, 2, *range(4, 31, 2)]),
    ("high", [1, *range(3, 31, 3)]),
])
def test_skipping_when_fatigued_settles_into_the_stable_rhythm(level, eaten):
    """每天 12:00 检查这一样，腻就不吃、不腻就吃：第 1 至 30 天吃的日子恰为稳定下来的节奏；在家天天吃同一顿（供餐的事
    那一行，没有品质）的节奏与此相同。"""
    for kind, key, quality in (("goods", DISH, "好"), ("contents", HOME_MEAL, None)):
        diner, days = Diner(level, "none"), []
        for day in range(1, 31):
            if diner.feeling(at(day), kind, key) != "fatigued":
                diner.eat(at(day), quality, kind, key)
                days.append(day)
        assert days == eaten


class _Quantile:
    """只给一次 gauss 的随机流替身：返回 mu + sigma × z。"""

    def __init__(self, z: float):
        """标准正态的一个分位数。"""
        self.z = z

    def gauss(self, mu: float, sigma: float) -> float:
        """按这个分位数给出的正态抽样。"""
        return mu + sigma * self.z


def _expected_weight(rating: float, quantiles: list[float]) -> float:
    """评分 rating 的店一份品质权重的期望：生产的 goods_quality 在标准正态的中点分位数上取平均。"""
    weights = [TASTE_QUALITY_WEIGHTS[goods_quality(rating, _Quantile(z))] for z in quantiles]
    return sum(weights) / len(weights)


def test_quality_weight_properties():
    """「品质权重」四条：评分约 3.1 以下的店平均下来习惯存量涨不起来（零点在 3.11 与 3.12 之间）；四星店平均每份相当于
    0.68 份品质好的；依恋度高的人连吃两周后要连着 5 份坏才不再顺口；刚吃了三回、才认准的时候一份坏就掉。坏的一份
    都没有结论。"""
    quantiles = [NormalDist().inv_cdf((index + 0.5) / 20000) for index in range(20000)]
    assert _expected_weight(3.1, quantiles) < 0
    assert _expected_weight(3.11, quantiles) < 0
    assert _expected_weight(3.12, quantiles) > 0
    assert round(_expected_weight(4.0, quantiles), 2) == 0.68
    loyal, habits, _ = _habits_after("high", range(1, 15))
    assert habits[-1] == pytest.approx(6.8382, abs=1e-4)
    for day, habit in zip(range(15, 19), (5.4162, 4.0403, 2.7091, 1.4212)):
        assert loyal.verdict(at(day), "坏") is None
        used(loyal, at(day), habit, True)
    used(loyal, at(19), 1.3750, True)
    assert loyal.verdict(at(19), "坏") is None
    used(loyal, at(19), 0.1750, False)
    fresh, habits, _ = _habits_after("high", range(1, 4))
    assert habits[-1] == pytest.approx(1.7422, abs=1e-4)
    used(fresh, at(4), 1.6856, True)
    assert fresh.verdict(at(4), "坏") is None
    used(fresh, at(4), 0.4856, False)


def _store_days(level: str, days: int) -> tuple[Diner, list[float], list[str | None]]:
    """在同一家店每天 12:00 换一样没吃过的商品、到店、品质好，熟店依恋度 none：返回人物、每天吃前的商铺行厌倦存量
    与每一份的结论。"""
    diner, before, verdicts = Diner(level, "none"), [], []
    for day in range(1, days + 1):
        before.append(diner.stocks(at(day), "stores", STORE).fatigue)
        assert diner.feeling(at(day), "goods", f"dish-{day:02d}") is None
        verdicts.append(diner.verdict(at(day), key=f"dish-{day:02d}", store_id=STORE))
    return diner, before, verdicts


def _store_low() -> None:
    """low：基本不会对整家店腻；60 天里每天 12:00 吃前与 13:00 都不腻（13:00 最大 0.9941），第 9 天那一份吃下之后不到 1，
    第 10 天那一份吃下之后 1.0034，过线最长 41.5 分钟。"""
    diner = Diner("low", "none")
    after, afternoon, past_41_minutes = {}, [], []
    for day in range(1, 61):
        assert diner.feeling(at(day), "stores", STORE) is None
        assert diner.verdict(at(day), key=f"dish-{day:02d}", store_id=STORE) is None
        after[day] = diner.feeling(at(day), "stores", STORE)
        if day in (9, 10):
            assert diner.stocks(at(day), "stores", STORE).fatigue == pytest.approx(
                {9: 0.9976, 10: 1.0034}[day], abs=1e-4)
        assert diner.feeling(at(day, 12, 41, 30), "stores", STORE) is None
        past_41_minutes.append(diner.feeling(at(day, 12, 41), "stores", STORE) == "fatigued")
        afternoon.append(diner.stocks(at(day, 13), "stores", STORE).fatigue)
        assert diner.feeling(at(day, 13), "stores", STORE) is None
    assert (after[9], after[10]) == (None, "fatigued")
    assert any(past_41_minutes)
    assert max(afternoon) == pytest.approx(0.9941, abs=1e-4)


@pytest.mark.parametrize("level", ["medium", "high", "low"])
def test_store_row_effects_per_level(level):
    """「商铺行」表：同一家店换着样每天一份。中档第五天这家店也腻，高档第三天就腻，低档基本不会对整家店腻；商品行每天都是
    新的，不腻也不顺口。"""
    if level == "low":
        _store_low()
        return
    days = {"medium": 5, "high": 3}[level]
    _, before, verdicts = _store_days(level, days)
    expected = {"medium": [0.4410, 0.7188, 0.8938, 1.0040], "high": [0.6930, 1.1295]}[level]
    assert before[1:] == [pytest.approx(value, abs=1e-4) for value in expected]
    assert verdicts == [None] * (days - 1) + ["store_fatigued"]


@pytest.mark.parametrize(("level", "first", "total"), [("low", 5, 1.56), ("medium", 3, 1.68), ("high", 2, 1.74)])
def test_daily_home_meal_is_fatigued_from_the_level_day(level, first, total):
    """在家天天吃同一顿（供餐的事那一行，没有品质按中，没有商铺）：结论是腻的日子恰从这一档的那一天起到第 30 天，每份
    腻着吃的应得合计 1.56、1.68、1.74。"""
    diner, provided, fatigued = Diner(level, "none"), [], []
    for day in range(1, 31):
        evidence = diner.eat(at(day), None, "contents", HOME_MEAL)
        if evidence is not None and evidence["verdict"] == "fatigued":
            fatigued.append(day)
            provided.append(evidence["provided"])
    assert fatigued == list(range(first, 31))
    assert sum(provided) == pytest.approx(total, abs=1e-9)
    assert diner.agent.taste_table.goods == {} and diner.agent.taste_table.stores == {}


def test_meals_without_quality_need_twice_the_portions():
    """供餐的事那一行没有品质、按中计，养成常吃的次数是品质好的一倍：熟店依恋度高第 3 份之后 0.8711、第 4 份之后
    1.1428 才顺口；中档第 7 份之后 0.9531、第 8 份之后 1.0721 才顺口。"""
    for level, portions, values in (("high", 4, (0.8711, 1.1428)), ("medium", 8, (0.9531, 1.0721))):
        diner, habits, familiar = _habits_after(level, range(1, portions + 1), None, "contents", HOME_MEAL)
        _after(habits, familiar, portions - 1, values[0], False)
        _after(habits, familiar, portions, values[1], True)
        assert not any(familiar[:-1])
        assert diner.agent.taste_table.goods == {}
