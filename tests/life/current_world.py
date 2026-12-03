"""@brief 现行消费者测试共用已提交世界的时刻、人物位置与口味表。"""

from worldmock.recording_engine.events.models import EventDraft
from worldmock.state.world.agent import TasteTable


def stage_moment(engine, moment=None, location=None, agent_id=1):
    """@brief 保存真实状态副本和测试设置事件，不替代任何人物动作结算。"""
    staged = engine.context.state.model_copy(deep=True)
    now = staged.current_time if moment is None else moment
    staged.current_time = now
    staged.pending_events = [event for event in staged.pending_events if event.due_at > now]
    person = staged.agents[agent_id]
    person.location_id = location or person.location_id
    person.body_settled_at = person.next_decision_at = now
    for session in staged.sessions.values():
        if session.agent_id == agent_id and session.status == "active" and session.kind == "stay":
            session.location_id = person.location_id
    staged.version += 1
    engine.context.store.commit(engine.context.state.model_dump(mode="json"), staged.model_dump(mode="json"), [EventDraft(
        event_type="environment_event", occurred_at=now, visibility="system", data={"kind": "test_world_staged"})])
    engine.context.state = staged


def stage_taste_table(engine, table: TasteTable, agent_id: int = 1) -> None:
    """@brief 提交一份只把这位人物的口味表换成 table 的世界副本并写一条测试设置事件；时刻、位置与别的状态都不改。"""
    staged = engine.context.state.model_copy(deep=True)
    staged.agents[agent_id].taste_table = table
    staged.version += 1
    staging = EventDraft(event_type="environment_event", occurred_at=staged.current_time, visibility="system",
                         data={"kind": "test_world_staged"})
    engine.context.store.commit(engine.context.state.model_dump(mode="json"), staged.model_dump(mode="json"), [staging])
    engine.context.state = staged
