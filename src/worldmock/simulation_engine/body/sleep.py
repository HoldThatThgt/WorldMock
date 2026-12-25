"""@brief 两过程睡眠与睡眠不足账的纯函数库（修订合同 2026-09-18）。

sleep_pressure 按 Daan、Beersma 与 Borbély（1984）两过程模型演化：清醒时
以 18.2h 时间常数趋近 1，睡眠时按每日睡眠需要量相对 8h 基准等比标定的时间常数
4.2×(sleep_need_hours/8.0)h 衰减；入睡阈值 H 与醒来阈值 L 采用 Daan 等（1984）
归一化五次谐波非对称昼夜波形绕昼夜相位摆动，困意为 (S−L)/(H−L) 截断到 [0, 1.2]。
sleep_deficit_hours 为独立账本：清醒按 sleep_need_hours/(24−sleep_need_hours)
每小时累积、睡眠每小时恢复 1h，钳制在 [0, 24]，并驱动食品
利用效率曲线。食品利用率只读取 WorldMock 固定身体常数。
"""

from __future__ import annotations

from worldmock.foundation.models import FrozenModel
from worldmock.exchange_engine.definitions.body_constants import BODY_CONSTANTS
import bisect
from collections.abc import Callable
import logging
import math
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from worldmock.state.world.agent import BodyState

_LOGGER = logging.getLogger(__name__)

#: 清醒过程时间常数（文献常数：两过程模型 Daan/Beersma/Borbély 1984，
#: 标准值取 npj Biological Timing and Sleep 2025 综述）。
AWAKE_TIME_CONSTANT_H = 18.2

#: 睡眠过程基准时间常数（文献常数：同上，对应 8.0h 每日睡眠需要量的 S 过程衰减基准值）。
SLEEP_TIME_CONSTANT_H = 4.2

#: 睡眠衰减基准时间常数对应的参考每日睡眠需要量（小时）。
REFERENCE_SLEEP_NEED_H = 8.0

#: 入睡阈值 H(t) 基线（文献常数：两过程模型标准值）。
SLEEP_ONSET_THRESHOLD_BASE = 0.67

#: 醒来阈值 L(t) 基线（文献常数：两过程模型标准值）。
WAKE_THRESHOLD_BASE = 0.17

#: 两条阈值的昼夜摆动振幅（文献常数：两过程模型标准值）。
THRESHOLD_AMPLITUDE = 0.12

#: Daan、Beersma 与 Borbély（1984）式 (3) 五次谐波非对称昼夜项系数。
_DAAN_HARMONICS: tuple[float, ...] = (0.97, 0.22, 0.07, 0.03, 0.001)

#: 五次谐波昼夜项正峰值相位（弧度，对应阈值最低点锚定到 chronotype_midsleep）。
_DAAN_PEAK_PHASE_RAD = 1.045057524025314

#: 五次谐波昼夜项正峰值幅值，用于归一化到 [-1, 1] 保持 H(t) 与 L(t) 振幅不变。
_DAAN_PEAK_VALUE = 1.003726120616440

#: 默认自由日睡眠中点（experiment_assumption：MCTQ 口径默认 04:00）。
DEFAULT_CHRONOTYPE_MIDSLEEP_H = 4.0

#: 困意截断上界（experiment_assumption：规格冻结截断窗口 [0, 1.2]）。
SLEEPINESS_CLIP_MAX = 1.2

#: 困意分级边界（experiment_assumption：与 felt.SLEEPINESS_BANDS 同一组档界，由测试锁定一致；KSS 等价刻度的标定见
#: 该表注释与 docs/design/04-simulation-engine.md），区间左闭右开：
#: <0.80 清醒、0.80–0.93 有点乏、0.93–1.07 困、1.07–1.18 很困、>=1.18 撑不住。
GRADE_TIRED_MIN = 0.80
GRADE_SLEEPY_MIN = 0.93
GRADE_VERY_SLEEPY_MIN = 1.07
GRADE_CANNOT_STAY_AWAKE_MIN = 1.18

#: 默认每日睡眠需要量（experiment_assumption：规格默认 7.5h）。
DEFAULT_SLEEP_NEED_H = 7.5

#: 睡眠需要量允许区间（experiment_assumption：人物卡片可声明 7–9h）。
SLEEP_NEED_MIN_H = 7.0
SLEEP_NEED_MAX_H = 9.0

#: 睡眠每小时恢复的不足账小时数（experiment_assumption：规格冻结速率）。
DEFICIT_RECOVERY_PER_SLEEP_H = 1.0

#: 睡眠不足账上下限（experiment_assumption：规格冻结钳制区间 [0, 24]）。
SLEEP_DEFICIT_MAX_H = 24.0

#: 非生物夜清醒且无跨日净欠觉时单次小憩上限（分钟）。
AWAKE_NAP_MAX_MINUTES = 45

#: 跨日净欠觉提示与放开清醒期长睡的门槛（小时，一刻钟）。
NET_SLEEP_DEBT_NOTICE_MIN_H = 0.25

#: 生物夜睡眠窗相对惯常入睡点（midsleep - sleep_need/2）的弹性前导缓冲（小时），避免侵入傍晚禁睡维持带。
BIOLOGICAL_NIGHT_ONSET_BUFFER_H = 1.25

#: 生物夜双阈值迟滞维持下界：高于醒来阈值 L(t)+0.075 时允许整块入睡与续睡。
NOCTURNAL_HYSTERESIS_MIN = 0.15

#: 睡中自然醒边界扫描粗步长（秒）：每 5 分钟探测一次后二分到整秒。
NATURAL_WAKE_SCAN_STEP_SECONDS = 300


class SleepinessGrade(StrEnum):
    """@brief 困意五档分级（英文代码，语义对应规格中文分级注释）。"""

    AWAKE = "awake"
    SLIGHTLY_TIRED = "slightly_tired"
    SLEEPY = "sleepy"
    VERY_SLEEPY = "very_sleepy"
    CANNOT_STAY_AWAKE = "cannot_stay_awake"


def _circadian_wave(hour: float, midsleep_hour: float) -> float:
    """@brief Daan-Beersma-Borbély (1984) 归一化五次谐波非对称昼夜波形 C(t) ∈ [-1, 1]。"""
    phi = _DAAN_PEAK_PHASE_RAD + 2.0 * math.pi * ((hour - midsleep_hour) % 24.0) / 24.0
    raw = sum(weight * math.sin(index * phi) for index, weight in enumerate(_DAAN_HARMONICS, start=1))
    return min(1.0, max(-1.0, raw / _DAAN_PEAK_VALUE))


def sleep_onset_threshold(hour: float,
                          midsleep_hour: float = DEFAULT_CHRONOTYPE_MIDSLEEP_H) -> float:
    """@brief 入睡阈值 H(t) = 0.67 − 0.12·C(t)，采用非对称五次谐波昼夜项。

    hour 为自当日零点起的小时数（允许越界，按 24h 周期解释）；midsleep_hour
    为阈值最低点时刻，取人物 chronotype_midsleep，默认 04:00；返回 [0.55, 0.79]，
    最高清醒阻力峰落在 midsleep_hour 前约 8.0h 的禁睡维持带。
    """
    return SLEEP_ONSET_THRESHOLD_BASE - THRESHOLD_AMPLITUDE * _circadian_wave(hour, midsleep_hour)


def wake_threshold(hour: float,
                   midsleep_hour: float = DEFAULT_CHRONOTYPE_MIDSLEEP_H) -> float:
    """@brief 醒来阈值 L(t) = 0.17 − 0.12·C(t)，采用与 H(t) 同源的非对称昼夜项。

    参数语义同 sleep_onset_threshold；返回 [0.05, 0.29]，与 H(t) 恒差 0.5。
    """
    return WAKE_THRESHOLD_BASE - THRESHOLD_AMPLITUDE * _circadian_wave(hour, midsleep_hour)


def sleepiness(pressure: float, hour: float,
               midsleep_hour: float = DEFAULT_CHRONOTYPE_MIDSLEEP_H) -> float:
    """@brief 困意 = (S − L(t)) / (H(t) − L(t))，截断到 [0, 1.2]。"""
    low = wake_threshold(hour, midsleep_hour)
    span = sleep_onset_threshold(hour, midsleep_hour) - low
    return min(max((pressure - low) / span, 0.0), SLEEPINESS_CLIP_MAX)


def sleepiness_grade(value: float) -> SleepinessGrade:
    """@brief 把困意数值映射到五档分级（区间左闭右开，>=1.18 撑不住；档界与 felt.SLEEPINESS_BANDS 相同）。"""
    if value < GRADE_TIRED_MIN:
        return SleepinessGrade.AWAKE
    if value < GRADE_SLEEPY_MIN:
        return SleepinessGrade.SLIGHTLY_TIRED
    if value < GRADE_VERY_SLEEPY_MIN:
        return SleepinessGrade.SLEEPY
    if value < GRADE_CANNOT_STAY_AWAKE_MIN:
        return SleepinessGrade.VERY_SLEEPY
    return SleepinessGrade.CANNOT_STAY_AWAKE


def pressure_after_awake(pressure: float, hours: float) -> float:
    """@brief 清醒推进：S(t+dt) = 1 − (1 − S(t))·exp(−dt/18.2h)，渐近趋近 1。"""
    if hours < 0:
        raise ValueError("awake duration cannot be negative")
    return 1.0 - (1.0 - pressure) * math.exp(-hours / AWAKE_TIME_CONSTANT_H)


def sleep_time_constant_hours(sleep_need_hours: float) -> float:
    """@brief 按每日睡眠需要量相对 8h 文献基准等比标定睡眠压力衰减时间常数 τ_s。"""
    validate_sleep_need_hours(sleep_need_hours)
    return SLEEP_TIME_CONSTANT_H * (sleep_need_hours / REFERENCE_SLEEP_NEED_H)


def pressure_after_sleep(pressure: float, hours: float, sleep_need_hours: float) -> float:
    """@brief 睡眠推进：S(t+dt) = S(t)·exp(−dt/τ_s(sleep_need))，指数衰减趋近 0。"""
    if hours < 0:
        _LOGGER.error("Sleep duration cannot be negative: %s", hours)
        raise ValueError("sleep duration cannot be negative")
    tau_s = sleep_time_constant_hours(sleep_need_hours)
    return pressure * math.exp(-hours / tau_s)


def initial_sleep_pressure(hour: float, slept_hours: float,
                           midsleep_hour: float, sleep_need_hours: float) -> float:
    """@brief 由场景起点时刻与已睡时长反推初始 sleep_pressure，不假定零。

    假设人物在入睡阈值穿越时刻入睡（S = H(入睡时刻)），此后按个人睡眠衰减
    时间常数 τ_s(sleep_need) 衰减。已睡时长为零时返回 H(起点)。

    :param hour: 场景起点自当日零点起的小时数。
    :param slept_hours: 起点前已连续睡眠的小时数（>= 0）。
    :param midsleep_hour: 人物 chronotype_midsleep。
    :param sleep_need_hours: 人物每日基础睡眠需要量（小时 [7, 9]）。
    """
    if slept_hours < 0:
        _LOGGER.error("Initial slept_hours cannot be negative: %s", slept_hours)
        raise ValueError("slept_hours cannot be negative")
    onset = sleep_onset_threshold(hour - slept_hours, midsleep_hour)
    return pressure_after_sleep(onset, slept_hours, sleep_need_hours)


def validate_sleep_need_hours(sleep_need_hours: float) -> float:
    """@brief 校验睡眠需要量在允许区间 [7, 9] 内，非法值抛 ValueError。"""
    if not SLEEP_NEED_MIN_H <= sleep_need_hours <= SLEEP_NEED_MAX_H:
        _LOGGER.error("sleep_need_hours out of bounds [7, 9]: %s", sleep_need_hours)
        raise ValueError(f"sleep_need_hours must be within [7, 9], got {sleep_need_hours}")
    return sleep_need_hours


def deficit_after_awake(deficit_hours: float, hours: float,
                        sleep_need_hours: float = DEFAULT_SLEEP_NEED_H) -> float:
    """@brief 清醒推进睡眠不足账：每小时累积 need/(24−need)，钳制到 [0, 24]。

    默认 7.5h 需要量对应约 0.4545 h/h；24−need 分母保证"清醒 need 小时 +
    睡眠 24−need 小时"的平衡日账目净零。
    """
    validate_sleep_need_hours(sleep_need_hours)
    if hours < 0:
        raise ValueError("awake duration cannot be negative")
    rate = sleep_need_hours / (24.0 - sleep_need_hours)
    return min(max(deficit_hours + rate * hours, 0.0), SLEEP_DEFICIT_MAX_H)


def deficit_after_sleep(deficit_hours: float, hours: float) -> float:
    """@brief 睡眠推进睡眠不足账：每小时恢复 1h，钳制到 [0, 24]。"""
    if hours < 0:
        raise ValueError("sleep duration cannot be negative")
    recovered = deficit_hours - DEFICIT_RECOVERY_PER_SLEEP_H * hours
    return min(max(recovered, 0.0), SLEEP_DEFICIT_MAX_H)


def net_sleep_debt_hours(deficit_hours: float, sleep_need_hours: float = DEFAULT_SLEEP_NEED_H) -> float:
    """@brief 计算跨日净欠觉 max(0, sleep_deficit_hours - sleep_need_hours)，剥离正常单日清醒期的基础周转额度。"""
    validate_sleep_need_hours(sleep_need_hours)
    return max(0.0, deficit_hours - sleep_need_hours)


def in_biological_night(
    hour: float,
    sleep_need_hours: float,
    midsleep_hour: float,
) -> bool:
    """@brief 判定本地时刻是否落在锚定每日睡眠需要量的生物夜睡眠窗口内。"""
    validate_sleep_need_hours(sleep_need_hours)
    offset = ((hour - midsleep_hour + 12.0) % 24.0) - 12.0
    half_need = sleep_need_hours / 2.0
    return -(half_need + BIOLOGICAL_NIGHT_ONSET_BUFFER_H) <= offset <= half_need


def biological_night_onset_clock(sleep_need_hours: float, midsleep_hour: float) -> str:
    """@brief 计算生物夜睡眠窗口起点对应的本地钟点 HH:MM（向窗口内取首个满足整分）。"""
    validate_sleep_need_hours(sleep_need_hours)
    onset_hours = (midsleep_hour - (sleep_need_hours / 2.0 + BIOLOGICAL_NIGHT_ONSET_BUFFER_H)) % 24.0
    total_minutes = math.ceil(onset_hours * 60.0 - 1e-9) % 1440
    if not in_biological_night(total_minutes / 60.0, sleep_need_hours, midsleep_hour):
        total_minutes = (total_minutes + 1) % 1440
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02d}:{minutes:02d}"


def long_sleep_allowed(
    sleepiness_value: float,
    deficit_hours: float,
    sleep_need_hours: float,
    hour: float,
    midsleep_hour: float,
) -> bool:
    """@brief 判定此刻生理上是否放开超过小憩上限的长睡：进入有点乏及以上、存在跨日净欠觉，或处于生物夜迟滞维持带。"""
    if sleepiness_value >= GRADE_TIRED_MIN:
        return True
    if net_sleep_debt_hours(deficit_hours, sleep_need_hours) >= NET_SLEEP_DEBT_NOTICE_MIN_H:
        return True
    if in_biological_night(hour, sleep_need_hours, midsleep_hour):
        return sleepiness_value >= NOCTURNAL_HYSTERESIS_MIN
    return False


def is_naturally_awake(
    pressure: float,
    deficit_hours: float,
    hour: float,
    midsleep_hour: float = DEFAULT_CHRONOTYPE_MIDSLEEP_H,
) -> bool:
    """@brief 判定睡眠中的身体是否已满足自然醒条件：睡眠不足账已归零且睡眠压力降至醒来阈值及以下。"""
    return deficit_hours <= 0.0 and pressure <= wake_threshold(hour, midsleep_hour)


def natural_wake_seconds(
    body: BodyState,
    hour_at: Callable[[int], float],
    elapsed_seconds: int,
    remaining_seconds: int,
) -> int | None:
    """@brief 预测进行中睡眠早于计划终点触发自然醒的首个正整秒偏移；不早醒时返回 None。"""
    start = max(
        1,
        AWAKE_NAP_MAX_MINUTES * 60 - elapsed_seconds,
        math.ceil(body.sleep_deficit_hours / DEFICIT_RECOVERY_PER_SLEEP_H * 3600.0),
    )
    if start >= remaining_seconds:
        return None
    if _awake_after(body, hour_at, start):
        return start
    previous, limit = start, remaining_seconds - 1
    while previous < limit:
        step = min(previous + NATURAL_WAKE_SCAN_STEP_SECONDS, limit)
        if _awake_after(body, hour_at, step):
            return _bisect_natural_wake(body, hour_at, previous, step)
        previous = step
    return None


def _awake_after(body: BodyState, hour_at: Callable[[int], float], seconds: int) -> bool:
    """@brief 按与身体共同结算同源的衰减公式判断继续睡给定秒数后是否达到自然醒。"""
    hours = seconds / 3600.0
    return is_naturally_awake(
        pressure_after_sleep(body.sleep_pressure, hours, body.sleep_need_hours),
        deficit_after_sleep(body.sleep_deficit_hours, hours),
        hour_at(seconds),
        body.chronotype_midsleep,
    )


def _bisect_natural_wake(body: BodyState, hour_at: Callable[[int], float], low: int, high: int) -> int:
    """@brief 在已确认跨过自然醒阈值的区间 (low, high] 内二分定位首个满足整秒。"""
    while high - low > 1:
        middle = (low + high) // 2
        if _awake_after(body, hour_at, middle):
            high = middle
        else:
            low = middle
    return high


class EfficiencyCurvePoint(FrozenModel):
    """@brief 效率曲线节点：输入睡眠不足小时数，输出效率乘数。

    输入与输出均为有界有限值（allow_inf_nan=False，nan/inf 构造即报错，
    ValidationError 是 ValueError 子类）；输入必须非负。
    """


    input_hours: float = Field(ge=0, allow_inf_nan=False)
    output_factor: float = Field(ge=0, allow_inf_nan=False)


def validate_efficiency_curve(points: tuple[EfficiencyCurvePoint, ...]) -> None:
    """@brief 校验效率曲线节点：非空且输入严格递增，失败抛 ValueError。"""
    if len(points) == 0:
        raise ValueError("efficiency curve needs at least one point")
    for left, right in zip(points, points[1:]):
        if not right.input_hours > left.input_hours:
            raise ValueError("efficiency curve inputs must strictly increase: "
                             f"{left.input_hours} -> {right.input_hours}")


def interpolate_efficiency(points: tuple[EfficiencyCurvePoint, ...], value: float) -> float:
    """@brief 在节点间线性插值；两端之外取边界节点值（调用前先校验节点）。"""
    validate_efficiency_curve(points)
    inputs = [point.input_hours for point in points]
    if value <= inputs[0]:
        return points[0].output_factor
    if value >= inputs[-1]:
        return points[-1].output_factor
    index = bisect.bisect_right(inputs, value) - 1
    left, right = points[index], points[index + 1]
    ratio = (value - left.input_hours) / (right.input_hours - left.input_hours)
    return left.output_factor + ratio * (right.output_factor - left.output_factor)


def food_utilization_efficiency(deficit_hours: float) -> float:
    """@brief 食品利用效率乘数：按 sleep_deficit_hours 在冻结节点间插值。"""
    points = tuple(EfficiencyCurvePoint(input_hours=point.input_value, output_factor=point.output_value)
                   for point in BODY_CONSTANTS.food_efficiency_curve)
    return interpolate_efficiency(points, deficit_hours)
