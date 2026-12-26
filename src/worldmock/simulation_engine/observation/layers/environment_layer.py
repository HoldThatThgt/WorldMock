"""@brief 环境层只显示时钟、四项体感、胃口、心念、可用余额、真实位置、天气、今天的工作安排与明天的日期、星期和上不上班。"""

from worldmock.configuration.persona.work_schedule import duty, tomorrow
from worldmock.foundation.time.readable import iso_time, money_phrase
from worldmock.resource_engine.catalog.travel_methods import travel_method
from worldmock.simulation_engine.activities.lifecycle import sessions
from worldmock.simulation_engine.body.craving import craving_lists
from worldmock.simulation_engine.body.palate import palate_lists
from worldmock.exchange_engine.definitions.constants import WEATHER_LABELS
from worldmock.simulation_engine.scheduling.clock.weather import current_temperature_c, current_weather
from worldmock.state.world.kinds import ActivityKind, SessionKind

_BODY_KEYS = ("appetite", "sleepiness", "relaxation", "social")


def environment_layer(context, levels: dict[str, str]) -> dict:
    """@brief 不把内部数量、账户、身份或任意地点类型放进人物提示；天气按当前锚定地点所属城市读取；胃口只给名称。"""
    city_id = context.catalog.locations[context.state.agents[context.agent_id].location_id].city_id
    return {"layer": "环境层", "observed_at": iso_time(context.state.current_time, context.config.timezone),
            "body": {key: levels[key] for key in _BODY_KEYS},
            "palate": palate_lists(context.agent, context.catalog, context.state.current_time),
            "craving": craving_lists(context.state, context.inputs, context.agent_id),
            "balance": money_phrase(context.state.accounts[context.agent.balance_account_id]),
            "location": _location(context),
            "weather": WEATHER_LABELS[current_weather(context.catalog, context.state, city_id)],
            "temperature_c": current_temperature_c(context.catalog, context.state, city_id),
            "duty": _duty(context),
            "tomorrow": _tomorrow(context)}


def _location(context) -> dict:
    """@brief 地点类型是数据集自由文本，不派生中文类型或菜单规则。"""
    session = sessions.current_session(context.state, context.agent_id)
    agent = context.state.agents[context.agent_id]
    if session is not None and session.kind == SessionKind.TRANSIT:
        travel = next(context.state.activities[key] for key in session.activity_ids
                      if context.state.activities[key].kind == ActivityKind.TRAVEL)
        destination = context.catalog.locations[travel.destination_id].display_name
        return {"session_kind": "transit", "name": f"去{destination}的路上",
                "travel_method": travel_method(context.catalog, travel.travel_method_id).name}
    return {"session_kind": "stay", "name": context.catalog.locations[agent.location_id].display_name}


def _duty(context) -> dict | None:
    """@brief 工作安排直接读取实际人设声明，地点显示名来自完整目录。"""
    schedule = context.persona.sociology.work_schedule
    if schedule is None:
        return None
    places = {key: row.display_name for key, row in context.catalog.locations.items()}
    return duty(schedule, context.state.current_time, context.config.timezone, places)


def _tomorrow(context) -> dict:
    """@brief 明天的日期、星期名与上不上班，按此刻所在本地日的下一天读实际人设声明；没有工作安排时 day 为 None。"""
    places = {key: row.display_name for key, row in context.catalog.locations.items()}
    return tomorrow(context.persona.sociology.work_schedule, context.state.current_time, context.config.timezone,
                    places)
