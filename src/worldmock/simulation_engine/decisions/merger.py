"""@brief 全局时钟屏障协调器：准备并行唤醒快照、开放沙盒、按人物编号重放消解冲突并原子落盘。"""

from __future__ import annotations

import copy
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from worldmock.foundation.errors import BusinessRuleError, ProtocolError
from worldmock.foundation.serialization import sha256_json
from worldmock.foundation.time.readable import local_date
from worldmock.recording_engine.events.models import RESOURCE_FLOWS_FIELD, EventDraft
from worldmock.recording_engine.storage.observation_parts import insert_parts
from worldmock.simulation_engine.actions import admission
from worldmock.simulation_engine.actions.dispatcher import ActionHandlers
from worldmock.simulation_engine.actions.name_resolution import name_book, resolve_start
from worldmock.simulation_engine.actions.start_group import ToolInvocation, group_rejection
from worldmock.simulation_engine.activities.assistant import assistant_activity
from worldmock.simulation_engine.activities.assistant.assistant_context import AssistantContextView
from worldmock.simulation_engine.activities.content.content_filter_recall import (
    RecallQuery,
    build_persona_brief,
    build_recent_memory,
    recall_batches,
)
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    eligible_contents,
    pinned_push_content,
)
from worldmock.simulation_engine.activities.content.interact import ContentFilterEmptyError
from worldmock.simulation_engine.activities.lifecycle import activity_control, sessions
from worldmock.simulation_engine.activities.lifecycle.activities import schedule_feedback
from worldmock.simulation_engine.activities.search import search_activity
from worldmock.simulation_engine.activities.search.search_catalog import SearchCatalogView
from worldmock.simulation_engine.activities.travel.navigation_foreground import settle_navigation
from worldmock.simulation_engine.commerce.purchase.purchase_phases import foreground_events
from worldmock.simulation_engine.decisions.sandbox import (
    AgentSandbox,
    _has_active_suspension,
    _rejected_draft,
    execute_invocation,
    execute_start_group,
)
from worldmock.simulation_engine.evidence.actions import (
    ActionRecordSpec,
    _activity_terminal_result,
    _result_draft_with_causes,
)
from worldmock.simulation_engine.evidence.model import record_failed_evidence, validate_failed_evidence
from worldmock.simulation_engine.evidence.stays import stay_events
from worldmock.simulation_engine.observation.layers.assistant_projection import assistant_details
from worldmock.simulation_engine.observation.layers.observe import ObservationBuilder, layer_changes
from worldmock.simulation_engine.observation.layers.result_projection import public_result
from worldmock.simulation_engine.observation.layers.search_projection import search_details
from worldmock.simulation_engine.observation.memory.days import day_bound
from worldmock.simulation_engine.observation.wording.activity_titles import title_index
from worldmock.simulation_engine.observation.wording.guidance import refusal_from_error, rejection_guidance
from worldmock.simulation_engine.scheduling.callbacks.callbacks import compare_callback_states
from worldmock.simulation_engine.scheduling.clock.rhythm import consume_progress_report_opportunity, next_decision_at
from worldmock.simulation_engine.scheduling.clock.time_advance import due_search_activities
from worldmock.simulation_engine.scheduling.plans import errands
from worldmock.simulation_engine.world.context import EngineContext
from worldmock.simulation_engine.world.world_updates import _put_activity, _put_agent, place_names
from worldmock.state.decisions.barrier import (
    AgentWakeupInput,
    AssistantCommitReceipt,
    AssistantSessionOutcome,
    AssistantTaskSpec,
    BarrierCommitReceipt,
    SandboxOutcome,
    SearchCommitReceipt,
    SearchSessionOutcome,
    SearchTaskSpec,
)
from worldmock.state.decisions.content_filter import ContentFilterOutcome, ContentFilterTaskSpec
from worldmock.state.decisions.day_session import DaySessionState
from worldmock.state.decisions.results import ActionResult
from worldmock.state.decisions.suspended import SuspendedLoopState
from worldmock.state.interaction.actions import BOUNDARY_TOOLS, START_TOOLS
from worldmock.state.interaction.content_filter_requests import validate_content_filter_selection
from worldmock.state.interaction.requests import StartMainActivityRequest, StartSideActivityRequest
from worldmock.state.world.kinds import ActionStatus, ActivityKind, ActivityStatus
from worldmock.state.world.world import WorldState, active_activities

_LOGGER = logging.getLogger(__name__)


class BarrierMerger:
    """@brief 管理同一全局时刻屏障的唤醒分配、隔离沙盒开启与多人物冲突顺序仲裁。"""

    def __init__(self, context: EngineContext, actions: ActionHandlers,
                 observations: ObservationBuilder, clock: Any) -> None:
        """@brief 绑定共享世界上下文、动作处理器、观察构建器与时钟节律协调器。"""
        self._context = context
        self._actions = actions
        self._observations = observations
        self._clock = clock
        self._staged_parts: dict[str, dict[str, str]] = {}

    def prepare_barrier(self, agent_ids: tuple[int, ...] | None = None) -> tuple[AgentWakeupInput, ...]:
        """@brief 不写库也不改变世界版本，为全部当前就绪人物装配只读唤醒快照。"""
        self._require_barrier_window()
        ready = self._ready_agent_ids()
        if not ready:
            _LOGGER.error("No ready agents at current time for barrier preparation")
            raise ProtocolError("No agents are ready for barrier")
        if agent_ids is not None and tuple(agent_ids) != ready:
            _LOGGER.error("Requested barrier agents %s differ from ready agents %s", agent_ids, ready)
            raise ProtocolError("Barrier agent_ids must match scheduled ready agents")
        wakeups = tuple(self._build_wakeup(aid) for aid in ready)
        for wakeup in wakeups:
            self._staged_parts[wakeup.wakeup_id] = dict(wakeup.observation_parts)
        return wakeups

    def open_sandbox(self, wakeup: AgentWakeupInput) -> AgentSandbox:
        """@brief 按给定唤醒快照为单个人物开启隔离内存沙盒。"""
        if wakeup.world_state_version != self._context.state.version:
            _LOGGER.error("Wakeup version %d disagrees with world version %d",
                          wakeup.world_state_version, self._context.state.version)
            raise ProtocolError("Wakeup world state version mismatch")
        if wakeup.observed_at != self._context.state.current_time:
            _LOGGER.error("Wakeup time disagrees with current simulation time")
            raise ProtocolError("Wakeup time mismatch")
        self._staged_parts[wakeup.wakeup_id] = dict(wakeup.observation_parts)
        return AgentSandbox(self._context, self._actions, self._observations, wakeup)

    def prepare_interact_filters(self, outcomes: Sequence[SandboxOutcome]) -> tuple[ContentFilterTaskSpec, ...]:
        """@brief 按 agent_id 升序预演前序非边界操作后提取非钉住推送的内容 app 主动打开任务并构造粗召回批次。"""
        tasks: list[ContentFilterTaskSpec] = []
        for outcome in sorted(outcomes, key=lambda item: item.agent_id):
            tasks.extend(self._interact_filter_tasks_for_outcome(outcome))
        return tuple(tasks)

    def stage_content_filters(self, outcomes: Sequence[ContentFilterOutcome]) -> None:
        """@brief 核验待提交过滤结果的键唯一性与模式数量自洽性并暂存至当前步上下文。"""
        validated: dict[str, ContentFilterOutcome] = {}
        for item in outcomes:
            _validate_staged_outcome(item, validated, self._context.staged_content_filters)
            validated[item.task_key] = item
        self._context.staged_content_filters.update(validated)

    def commit_barrier(self, outcomes: Sequence[SandboxOutcome]) -> BarrierCommitReceipt:
        """@brief 按 agent_id 升序重放并仲裁各人物沙盒操作，单事务原子落盘并返回提交回执。"""
        try:
            self._require_barrier_window()
            ordered = self._validate_outcomes(outcomes)
            staged = self._context.state.model_copy(deep=True)
            drafts: list[EventDraft] = []
            parts: dict[str, str] = {}
            committed: list[int] = []
            conflicts: list[int] = []
            compaction_batches: list[SandboxOutcome] = []
            for outcome in ordered:
                self._staged_parts.pop(outcome.wakeup_id, None)
                parts.update(outcome.observation_parts)
                staged, ag_drafts, ok = self._merge_one_outcome(staged, outcome)
                drafts.extend(ag_drafts)
                if ok:
                    committed.append(outcome.agent_id)
                    if outcome.compaction_records:
                        compaction_batches.append(outcome)
                else:
                    conflicts.append(outcome.agent_id)
            staged, all_drafts = self._finalize_barrier(staged, drafts)
            with self._context.store.connection:
                if parts:
                    insert_parts(self._context.store.connection, parts)
                self._context.commit_step(staged, all_drafts)
            self._write_commit_logs(staged.current_time, committed, conflicts)
            self._write_compaction_logs(staged.current_time, compaction_batches)
            return BarrierCommitReceipt(
                committed_agent_ids=tuple(committed), conflict_requeued_agent_ids=tuple(conflicts),
                world_state_version=staged.version, event_seq_last=self._context.store.last_event_seq,
            )
        finally:
            self._context.staged_content_filters.clear()

    def due_searches(self) -> tuple[tuple[SearchTaskSpec, SearchCatalogView], ...]:
        """@brief 返回所有已到计划终点、尚在进行中的搜索子任务及其只读目录视图。"""
        due = due_search_activities(self._context.state)
        return tuple(search_activity.build_search_task(self._context.inputs, self._context.state, item)
                     for item in due)

    def complete_searches(self, outcomes: Sequence[SearchSessionOutcome]) -> SearchCommitReceipt:
        """@brief 在主线程同步完成 Fact Guard 核对、属性归因与副槽位释放。"""
        due = due_search_activities(self._context.state)
        return search_activity.complete_searches(self._context, due, outcomes)

    def due_assistants(self) -> tuple[tuple[AssistantTaskSpec, AssistantContextView], ...]:
        """@brief 返回所有已到计划终点、尚在进行中的个人助手子任务及其多源只读视图。"""
        due = assistant_activity.due_assistant_activities(self._context.state)
        return tuple(assistant_activity.build_assistant_task(self._context, item) for item in due)

    def complete_assistants(self, outcomes: Sequence[AssistantSessionOutcome]) -> AssistantCommitReceipt:
        """@brief 在主线程同步完成个人助手双重 Fact Guard 核对、会话滑窗更新与副槽位释放。"""
        due = assistant_activity.due_assistant_activities(self._context.state)
        return assistant_activity.complete_assistant_activities(self._context, due, outcomes)

    def record_failed_evidence(self, agent_id: int, wakeup_id: str | None, drafts: Sequence[EventDraft]) -> None:
        """@brief 在并发异常中止前将人物尚在沙盒或推送过滤中的纯模型及唤醒草稿补写入库。"""
        checked = validate_failed_evidence(agent_id, wakeup_id, drafts)
        parts = self._staged_parts.pop(wakeup_id, None) if wakeup_id is not None else None
        if checked and parts and any(draft.event_type == "observation" for draft in checked):
            with self._context.store.connection:
                insert_parts(self._context.store.connection, parts)
                record_failed_evidence(self._context, agent_id, wakeup_id, checked)
            return
        record_failed_evidence(self._context, agent_id, wakeup_id, checked)

    def _interact_filter_tasks_for_outcome(self, outcome: SandboxOutcome) -> list[ContentFilterTaskSpec]:
        """@brief 在独立只读副本上重放本人物前序非边界操作，再为内容 app 打开操作装配过滤任务。"""
        tasks: list[ContentFilterTaskSpec] = []
        preview = self._context.state.model_copy(deep=True)
        handlers = ActionHandlers(self._context, self._actions.storefront)
        ops, idx = outcome.action_operations, 0
        while idx < len(ops):
            if _is_start_pair(ops, idx):
                task = self._start_pair_interact_task(preview, outcome, ops[idx], ops[idx + 1])
                if task is not None:
                    tasks.append(task)
                idx += 2
                continue
            op = ops[idx]
            idx += 1
            if op.get("tool_name") == START_TOOLS[1] and op.get("request", {}).get("action") == "interact":
                stay_id = admission.present_location(preview, outcome.agent_id)
                task = self._build_interact_filter_task(preview, stay_id, outcome, op)
                if task is not None:
                    tasks.append(task)
                continue
            if op.get("tool_name") not in BOUNDARY_TOOLS:
                preview = self._preview_control_op(preview, handlers, outcome, op)
        return tasks

    def _preview_control_op(
        self,
        preview: WorldState,
        handlers: ActionHandlers,
        outcome: SandboxOutcome,
        op: dict[str, Any],
    ) -> WorldState:
        """@brief 在丢弃式世界副本上预演单条前序非边界控制动作，不污染引擎草稿与共享状态。"""
        _, inv = _op_request(preview.current_time, outcome, op)
        try:
            updated, _ = handlers.dispatch(preview, [inv])
        except BusinessRuleError as error:
            _LOGGER.error(
                "Preview replay of non-boundary op %s failed for agent %d: %s",
                op.get("action_id"), outcome.agent_id, error,
            )
            return preview
        handlers.drain_drafts()
        handlers.drain_causes()
        return updated

    def _start_pair_interact_task(
        self,
        preview: WorldState,
        outcome: SandboxOutcome,
        first: dict[str, Any],
        second: dict[str, Any],
    ) -> ContentFilterTaskSpec | None:
        """@brief 为成组开始中的内容 app 打开装配过滤任务：保留出发前停留点，同组出行时预演进入路上会话。"""
        main_op = first if first["tool_name"] == START_TOOLS[0] else second
        side_op = second if main_op is first else first
        if side_op.get("request", {}).get("action") != "interact":
            return None
        stay_id = admission.present_location(preview, outcome.agent_id)
        filter_state = preview
        if main_op.get("request", {}).get("action") == "travel":
            main_req = StartMainActivityRequest.model_validate(main_op["request"])
            main_res = resolve_start(name_book(main_op["observation"]), START_TOOLS[0], main_req)
            if not main_res.failures and main_res.rows:
                filter_state = sessions.begin_transit(
                    preview, outcome.agent_id, main_res.rows[0]["object_id"],
                    place_names(self._context.catalog), opened_by_action_id=main_op["action_id"],
                )
        return self._build_interact_filter_task(filter_state, stay_id, outcome, side_op)

    def _build_interact_filter_task(
        self,
        state: WorldState,
        stay_id: str | None,
        outcome: SandboxOutcome,
        op: dict[str, Any],
    ) -> ContentFilterTaskSpec | None:
        """@brief 解析单条内容 app 打开操作，基于当前预览状态跳过钉住推送直通并装配按需过滤任务规格。"""
        if op.get("tool_name") != START_TOOLS[1] or op.get("request", {}).get("action") != "interact":
            return None
        req = StartSideActivityRequest.model_validate(op["request"])
        resolved = resolve_start(name_book(op["observation"]), START_TOOLS[1], req)
        if resolved.failures or not resolved.rows or resolved.rows[0].get("kind") != "app":
            return None
        app_id = resolved.rows[0]["object_id"]
        catalog = self._context.catalog
        action_id = op["action_id"]
        content_req = ContentRequest(outcome.agent_id, app_id, stay_id, f"activity-{action_id}")
        eligible = eligible_contents(catalog, state, content_req)
        if req.detail is None and pinned_push_content(eligible, state, content_req):
            return None
        query = RecallQuery("interact", f"content-filter:{action_id}", req.detail, op.get("note"))
        batches = recall_batches(catalog, state, content_req, query)
        persona = self._context.persona_by_id[outcome.agent_id]
        zone = self._context.config.timezone
        local = datetime.fromtimestamp(state.current_time, ZoneInfo(zone))
        return ContentFilterTaskSpec(
            task_key=f"interact:{action_id}", channel="interact", agent_id=outcome.agent_id,
            app_id=app_id, app_name=catalog.apps[app_id].name, occurred_at=state.current_time,
            local_date=local_date(state.current_time, zone), local_clock=local.strftime("%H:%M"),
            location_name=None if stay_id is None else catalog.locations[stay_id].display_name,
            in_transit=stay_id is None, wakeup_id=outcome.wakeup_id, action_id=action_id,
            scheduled_id=None, intent=req.detail, self_note=op.get("note"),
            persona_brief=build_persona_brief(persona), prior_facts=tuple(persona.initial_state.prior_facts),
            recent_memory=build_recent_memory(self._context, outcome.agent_id, state.current_time),
            world_context=self._context.config.world_context, candidate_batches=batches,
        )

    def _require_barrier_window(self) -> None:
        """@brief 禁止在零点未决、有到期搜索或到期个人助手未收尾时准备或提交人物唤醒屏障。"""
        if self._clock.midnight_rhythm_pending:
            _LOGGER.error("Barrier rejected while midnight rhythm is pending")
            raise ProtocolError("Midnight rhythm is pending")
        if due_search_activities(self._context.state):
            _LOGGER.error("Barrier rejected while due searches remain incomplete")
            raise ProtocolError("Due searches must complete before decision barrier")
        if assistant_activity.due_assistant_activities(self._context.state):
            _LOGGER.error("Barrier rejected while due assistants remain incomplete")
            raise ProtocolError("Due assistants must complete before decision barrier")

    def _ready_agent_ids(self) -> tuple[int, ...]:
        """@brief 按人物编号升序筛选当前时刻就绪可唤醒的人物。"""
        state = self._context.state
        if state.current_time >= state.end_time:
            return ()
        return tuple(
            aid for aid in sorted(state.agents)
            if state.agents[aid].next_decision_at <= state.current_time
        )

    def _build_wakeup(self, agent_id: int) -> AgentWakeupInput:
        """@brief 为单个人物生成常规唤醒或搜索恢复唤醒的只读输入快照，校验跨日会话并装配当日事件与边界增量。"""
        state = self._context.state
        agent = state.agents[agent_id]
        today = local_date(state.current_time, self._context.config.timezone)
        raw_session = agent.day_session
        day_session = raw_session if raw_session is not None and raw_session.local_date == today else None
        loaded_keys = () if day_session is None else day_session.loaded_target_keys
        obs, parts = self._observations.build_wakeup_observation(agent, loaded_keys)
        obs["observation_event_id"] = uuid4().hex
        settled_events = _settled_day_events(self._context, agent_id, today, state.current_time)
        loop = agent.suspended_loop
        susp_act = None if loop is None else state.activities.get(loop.activity_id)
        if loop is None or (susp_act is not None and susp_act.status == ActivityStatus.ACTIVE):
            wakeup_id = f"{state.run_id}:wake:{state.current_time}:v{state.version}:a{agent_id}"
            delta = (
                None if day_session is None
                else _regular_boundary_delta(self._context, agent_id, day_session, obs)
            )
            return AgentWakeupInput(
                wakeup_id=wakeup_id, agent_id=agent_id, observed_at=state.current_time,
                world_state_version=state.version, mode="regular", observation=obs,
                observation_parts=parts, action_seq_start=1, run_id=state.run_id,
                local_date=today, day_session=day_session,
                boundary_delta_payload=delta, settled_day_events=settled_events,
            )
        if susp_act is None or susp_act.status != ActivityStatus.COMPLETED:
            _LOGGER.error("Agent %d resume_%s lacks completed activity %s", agent_id, loop.kind, loop.activity_id)
            raise ProtocolError(f"Resumed {loop.kind} requires completed {loop.kind} activity")
        mode, payload = _resume_mode_and_payload(self._context, loop, susp_act, day_session, obs)
        seq = _next_action_seq(loop)
        return AgentWakeupInput(
            wakeup_id=loop.wakeup_id, agent_id=agent_id, observed_at=state.current_time,
            world_state_version=state.version, mode=mode, observation=obs,
            observation_parts=parts, action_seq_start=seq,
            suspended_loop=loop, resume_result_payload=payload,
            run_id=state.run_id, local_date=today, day_session=day_session,
            boundary_delta_payload=None, settled_day_events=settled_events,
        )

    def _validate_outcomes(self, outcomes: Sequence[SandboxOutcome]) -> list[SandboxOutcome]:
        """@brief 核验屏障提交包非空、无重复人物且与当前就绪人物一致，并按 agent_id 升序排列。"""
        if not outcomes:
            _LOGGER.error("Barrier commit received no outcomes")
            raise ProtocolError("Barrier commit requires at least one outcome")
        seen: set[int] = set()
        ready = set(self._ready_agent_ids())
        for outcome in outcomes:
            if outcome.agent_id in seen:
                _LOGGER.error("Duplicate agent %d in barrier commit", outcome.agent_id)
                raise ProtocolError("Duplicate agent in barrier commit")
            if outcome.agent_id not in ready:
                _LOGGER.error("Outcome agent %d is not scheduled in current barrier", outcome.agent_id)
                raise ProtocolError("Outcome agent is not scheduled in barrier")
            seen.add(outcome.agent_id)
        return sorted(outcomes, key=lambda item: item.agent_id)

    def _merge_one_outcome(self, staged: WorldState,
                           outcome: SandboxOutcome) -> tuple[WorldState, list[EventDraft], bool]:
        """@brief 将单个人物的沙盒操作顺序重放并应用到 staged，发生跨人物冲突时仅回滚本人编辑。"""
        before = staged.model_copy(deep=True)
        prelude, direct_drafts = _partition_drafts(outcome)
        filter_drafts = _collect_filter_drafts(self._context, outcome, staged.current_time)
        filter_rejected = False
        self._actions.drain_causes()
        try:
            if outcome.action_operations:
                staged, op_drafts, filter_rejected = self._replay_agent_ops(staged, outcome)
                all_agent_drafts = [*prelude, *filter_drafts, *op_drafts]
            else:
                staged = self._apply_direct_state(staged, outcome)
                all_agent_drafts = [*direct_drafts, *filter_drafts]
        except BusinessRuleError as conflict:
            _LOGGER.error("Barrier merge conflict rolled back for agent %d: %s", outcome.agent_id, conflict)
            self._actions.drain_causes()
            self._actions.drain_drafts()
            conflict_evts = _conflict_drafts(self._context, before, outcome, conflict)
            return _conflict_rollback(before, outcome.agent_id), [*prelude, *filter_drafts, *conflict_evts], False
        self._context.callback_causes.update(self._actions.drain_causes())
        if outcome.action_operations:
            staged = _apply_prelude_relaxation(staged, outcome.agent_id, prelude)
        staged = self._finish_committed_agent(staged, outcome, filter_rejected=filter_rejected)
        all_agent_drafts.extend(_compaction_drafts(staged.current_time, outcome))
        return staged, all_agent_drafts, True

    def _replay_agent_ops(self, staged: WorldState,
                          outcome: SandboxOutcome) -> tuple[WorldState, list[EventDraft], bool]:
        """@brief 在最新共享状态 staged 上按成组开始或单条次序重放单个人物的所有已受理世界操作。"""
        op_drafts: list[EventDraft] = []
        ops, idx = outcome.action_operations, 0
        while idx < len(ops):
            if _is_start_pair(ops, idx):
                pair = ops[idx:idx + 2]
                reqs_invs = [_op_request(staged.current_time, outcome, item) for item in pair]
                ids = [(item["accepted_event_id"], item["result_event_id"]) for item in pair]
                try:
                    staged, _, emitted = execute_start_group(
                        self._context, self._actions, staged, [inv for _, inv in reqs_invs], ids,
                    )
                except ContentFilterEmptyError as empty_error:
                    _LOGGER.error(
                        "Start group interact content filter returned empty for agent %d app %s",
                        outcome.agent_id, empty_error.app_name,
                    )
                    op_drafts.extend(self._filter_empty_drafts(staged, outcome, reqs_invs, empty_error))
                    return staged, op_drafts, True
                op_drafts.extend([*(draft for draft, _ in reqs_invs), *emitted])
                idx += 2
            else:
                op = ops[idx]
                req_draft, inv = _op_request(staged.current_time, outcome, op)
                try:
                    staged, _, emitted = execute_invocation(
                        self._context, self._actions, staged, inv, (op["accepted_event_id"], op["result_event_id"]),
                    )
                except ContentFilterEmptyError as empty_error:
                    _LOGGER.error(
                        "Single interact content filter returned empty for agent %d app %s",
                        outcome.agent_id, empty_error.app_name,
                    )
                    op_drafts.extend(self._filter_empty_drafts(staged, outcome, [(req_draft, inv)], empty_error))
                    return staged, op_drafts, True
                op_drafts.extend([req_draft, *emitted])
                idx += 1
        return staged, op_drafts, False

    def _filter_empty_drafts(
        self,
        staged: WorldState,
        outcome: SandboxOutcome,
        reqs_invs: Sequence[tuple[EventDraft, ToolInvocation]],
        empty_error: ContentFilterEmptyError,
    ) -> list[EventDraft]:
        """@brief 排空失败边界草稿并为内容过滤空结果构造单条或成组业务拒绝证据草稿。"""
        self._actions.drain_drafts()
        self._actions.resource_changes.clear()
        failed_invs = [inv for _, inv in reqs_invs]
        rejection = group_rejection(failed_invs, refusal_from_error(empty_error), tuple(range(len(failed_invs))))
        guidance = rejection_guidance(rejection)
        causes = [req_draft.event_id for req_draft, _ in reqs_invs]
        emitted: list[EventDraft] = [req_draft for req_draft, _ in reqs_invs]
        for req_draft, inv in reqs_invs:
            spec = ActionRecordSpec(outcome.wakeup_id, inv.action_id, inv.tool_name,
                                    inv.request_sha256, req_draft.event_id)
            result = ActionResult(
                action_id=inv.action_id, agent_id=outcome.agent_id, status=ActionStatus.REJECTED,
                occurred_at=staged.current_time, message=guidance["reason"],
                error_code=str(rejection), data=guidance,
            )
            emitted.extend([
                _rejected_draft(self._context, staged, spec, (result, guidance, causes)),
                _result_draft_with_causes(spec, result, "action_result", causes),
            ])
        return emitted

    def _apply_direct_state(self, staged: WorldState, outcome: SandboxOutcome) -> WorldState:
        """@brief 无操作列表的纯状态产出路径：按人物孤立复制对应人物更新与新活动记录。"""
        aid = outcome.agent_id
        changed = _put_agent(staged, outcome.state.agents[aid].model_copy(deep=True))
        for key, act in outcome.state.activities.items():
            if act.agent_id == aid and key not in self._context.state.activities:
                changed = _put_activity(changed, changed.agents[aid], act.model_copy(deep=True))
        return changed

    def _finish_committed_agent(
        self, staged: WorldState, outcome: SandboxOutcome, *, filter_rejected: bool = False,
    ) -> WorldState:
        """@brief 为无冲突人物更新挂起/完成态、日会话状态、消费播报与反馈时机。"""
        aid = outcome.agent_id
        staged = consume_progress_report_opportunity(staged, aid, self._context.config.progress_report_interval_seconds)
        for act in staged.activities.values():
            if act.agent_id == aid and act.status == ActivityStatus.ACTIVE and (
                act.next_interaction_at is not None and act.next_interaction_at <= staged.current_time
            ):
                staged.activities[act.activity_id] = schedule_feedback(
                    act, staged.current_time, self._context.config.activity_feedback_seconds)
        staged = self._observations.snapshot_decision_references(staged, [aid])
        agent = staged.agents[aid]
        if outcome.status == "suspended" and not filter_rejected:
            loop = outcome.state.agents[aid].suspended_loop
            agent = agent.model_copy(
                update={"suspended_loop": loop, "day_session": outcome.day_session, "pending_wake_reasons": []},
                deep=True,
            )
            return _put_agent(staged, agent.model_copy(update={
                "next_decision_at": next_decision_at(self._context, staged, agent)}))
        prev_loop = agent.suspended_loop
        keep_loop = (
            prev_loop
            if prev_loop is not None
            and _has_active_suspension(staged, aid)
            and prev_loop.pending_tool_call_id in outcome.day_session.pending_boundary_calls
            else None
        )
        reasons = ["rejection_feedback"] if filter_rejected else []
        agent = agent.model_copy(
            update={"suspended_loop": keep_loop, "day_session": outcome.day_session, "pending_wake_reasons": reasons},
            deep=True,
        )
        next_at = (
            staged.current_time
            if filter_rejected or _needs_follow_up(staged, outcome, aid)
            else next_decision_at(self._context, staged, agent)
        )
        return _put_agent(staged, agent.model_copy(update={"next_decision_at": next_at}))

    def _finalize_barrier(self, staged: WorldState, drafts: list[EventDraft]) -> tuple[WorldState, list[EventDraft]]:
        """@brief 在屏障提交末尾统一结算个人事务、阈下回调、导航前台、购买前台与地点停留事件。"""
        staged, errand_drafts = errands.settle(staged, drafts)
        drafts.extend(errand_drafts)
        cb = compare_callback_states(self._context.state, staged, self._context.catalog,
                                     drafts, self._context.callback_causes)
        staged, nav = settle_navigation(self._context.state, cb.state, self._context.catalog)
        all_drafts = [*drafts, *cb.drafts, *nav, *foreground_events(self._context.state, staged),
                      *stay_events(self._context.state, staged, drafts)]
        staged.version = self._context.state.version + 1
        return staged, all_drafts

    def _write_commit_logs(self, moment: int, committed: list[int], conflicts: list[int]) -> None:
        """@brief 记录本次屏障提交的运维日志。"""
        self._context.ops.log(
            moment, "barrier", "info",
            {"code": "BARRIER_COMMITTED",
             "detail": f"Barrier committed agents={committed} conflicts={conflicts}",
             "committed_agent_ids": committed, "conflict_requeued_agent_ids": conflicts},
        )

    def _write_compaction_logs(self, moment: int, outcomes: Sequence[SandboxOutcome]) -> None:
        """@brief 为已提交唤醒中发生的日内 Compaction 写入运维日志。"""
        for outcome in outcomes:
            for record in outcome.compaction_records:
                self._context.ops.log(
                    moment, "day_session", "info",
                    {
                        "code": "DAY_SESSION_COMPACTED",
                        "detail": f"Agent {outcome.agent_id} day session compacted",
                        "agent_id": outcome.agent_id,
                        **dict(record),
                    },
                )


def _needs_follow_up(staged: WorldState, outcome: SandboxOutcome, agent_id: int) -> bool:
    """@brief 无边界收口动作但发生拒绝、仍待收尾或无进行中活动时，保持当前时刻就绪。"""
    ops = outcome.action_operations
    if any(item.get("tool_name") in BOUNDARY_TOOLS for item in ops):
        return False
    if not ops:
        return any(draft.event_type == "action_rejected" for draft in outcome.evidence_drafts)
    return bool(
        activity_control.pending_conclusions(activity_control.open_activities(staged, agent_id))
        or not active_activities(staged, agent_id)
    )


def _compaction_drafts(occurred_at: int, outcome: SandboxOutcome) -> list[EventDraft]:
    """@brief 为已提交唤醒的日内 Compaction 构造系统环境事件草稿。"""
    return [
        EventDraft(
            event_type="environment_event",
            occurred_at=occurred_at,
            agent_id=outcome.agent_id,
            wakeup_id=outcome.wakeup_id,
            caused_by=[outcome.observation_event_id],
            visibility="system",
            source_kind="environment",
            data={"kind": "day_session_compacted", **dict(record)},
        )
        for record in outcome.compaction_records
    ]


def _settled_day_events(context: EngineContext, agent_id: int, today: str, now: int) -> tuple[dict[str, Any], ...]:
    """@brief 从只读存储预先装配当日已提交的动作与环境事件供日内 Compaction 摘要使用。"""
    store = context.store
    bound = day_bound(store, today, context.config.timezone, now)
    if store.last_event_seq <= bound:
        return ()
    zone = ZoneInfo(context.config.timezone)
    rows: list[dict[str, Any]] = []
    for event in store.iter_events(store.last_event_seq, bound):
        if event.agent_id not in (None, agent_id):
            continue
        if event.event_type not in {"action_result", "activity_progress", "environment_event"}:
            continue
        rows.append({
            "event_seq": event.event_seq,
            "event_type": event.event_type,
            "occurred_at": event.occurred_at,
            "clock": datetime.fromtimestamp(event.occurred_at, zone).strftime("%H:%M"),
            "activity_id": event.activity_id,
            "visibility": event.visibility,
            "data": copy.deepcopy(event.data),
            "resource_changes": dict(event.resource_changes),
        })
    return tuple(rows)


def _regular_boundary_delta(
    context: EngineContext,
    agent_id: int,
    day_session: DaySessionState,
    obs: Mapping[str, Any],
) -> dict[str, Any]:
    """@brief 为同日后续常规唤醒构造配对 role=tool 边界增量载荷，含拒绝反馈交付。"""
    if "rejection_feedback" in obs.get("wake_reasons", ()):
        rejected = [
            event for event in context.store.read_agent_events("action_result", agent_id)
            if event.occurred_at == context.state.current_time
            and event.data.get("status") == ActionStatus.REJECTED.value
        ]
        if rejected:
            return {
                "ok": False,
                "result": public_result(rejected[-1].data, context.inputs),
                "boundary": _boundary_info(day_session, obs),
                "changes": layer_changes(day_session.last_observed_layers, obs),
            }
    observed_at = obs["environment_layer"]["observed_at"]
    return {
        "ok": True,
        "result": {"status": "settled", "observed_at": observed_at},
        "boundary": _boundary_info(day_session, obs),
        "changes": layer_changes(day_session.last_observed_layers, obs),
    }


def _boundary_info(day_session: DaySessionState, obs: Mapping[str, Any]) -> dict[str, Any]:
    """@brief 构造跨唤醒及搜索恢复增量载荷中的 boundary 描述块。"""
    return {
        "observed_at": obs["environment_layer"]["observed_at"],
        "wake_reasons": list(obs.get("wake_reasons", ())),
        "events": _boundary_events(day_session, obs),
    }


def _boundary_events(day_session: DaySessionState, obs: Mapping[str, Any]) -> list[str]:
    """@brief 提取与本次唤醒边界推进相关的简短结算描述列表。"""
    prev = day_session.last_observed_layers
    prev_pending = set(prev.get("tool_layer", {}).get("gate", {}).get("pending_conclusions", ()))
    items = [
        f"{name}结束"
        for name in obs.get("tool_layer", {}).get("gate", {}).get("pending_conclusions", ())
        if name not in prev_pending
    ]
    prev_events = prev.get("progress_layer", {}).get("events", ())
    for event in obs.get("progress_layer", {}).get("events", ()):
        if event in prev_events or not isinstance(event, Mapping):
            continue
        summary = _progress_event_summary(event)
        if summary:
            items.append(summary)
    return list(dict.fromkeys(items))


def _progress_event_summary(event: Mapping[str, Any]) -> str | None:
    """@brief 将单条进度层事件简化为不含内部身份的边界提示短语。"""
    kind = event.get("type")
    if kind == "delivery":
        return str(event.get("message") or "")
    if kind == "app_push":
        return f"{event.get('app')}：{event.get('title')}"
    if kind == "plan_reminder":
        return str(event.get("goal") or "")
    if kind in {"errand_reminder", "errand_completed"}:
        return str(event.get("errand") or "")
    if kind in {"callback_reminder", "balance_decreased"}:
        return str(event.get("text") or event.get("message") or "")
    return None


def _resume_mode_and_payload(
    context: EngineContext,
    loop: SuspendedLoopState,
    act: Any,
    day_session: DaySessionState | None,
    obs: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """@brief 按挂起循环种类校验完成活动类型并生成恢复模式及配对工具载荷。"""
    expected = ActivityKind.SEARCH if loop.kind == "search" else ActivityKind.ASSISTANT
    if act.kind != expected:
        _LOGGER.error("Suspended loop kind %s disagrees with completed activity kind %s", loop.kind, act.kind)
        raise ProtocolError("Suspended loop kind disagrees with completed activity")
    if loop.kind == "assistant":
        payload = None if day_session is None else _resume_assistant_payload(context, act, day_session, obs)
        return "resume_assistant", payload
    payload = None if day_session is None else _resume_search_payload(context, act, day_session, obs)
    return "resume_search", payload


def _resume_base_payload(
    context: EngineContext, act: Any, day_session: DaySessionState, obs: dict[str, Any],
) -> dict[str, Any]:
    """@brief 构造挂起恢复工具结果载荷共用的终态结果、边界摘要与观察差量。"""
    index = title_index(context.catalog)
    term = _activity_terminal_result(context.state, act, act.ended_at or context.state.current_time, index)
    return {
        "result": public_result(term.model_dump(mode="json"), context.inputs),
        "boundary": _boundary_info(day_session, obs),
        "changes": layer_changes(day_session.last_observed_layers, obs),
    }


def _resume_search_payload(context: EngineContext, act: Any, day_session: DaySessionState,
                           obs: dict[str, Any]) -> dict[str, Any]:
    """@brief 为搜索到期后恢复原对话构造包含 Fact Guard 报价、详情与基于会话基准层差量的工具结果载荷。"""
    base = _resume_base_payload(context, act, day_session, obs)
    return {
        "ok": True,
        "result": base["result"],
        "search": search_details(act.model_dump(mode="json"), context.inputs),
        "boundary": base["boundary"],
        "changes": base["changes"],
    }


def _resume_assistant_payload(context: EngineContext, act: Any, day_session: DaySessionState,
                              obs: dict[str, Any]) -> dict[str, Any]:
    """@brief 为个人助手到期后恢复原对话构造包含自然语言解答、核验卡片与层差量的工具结果载荷。"""
    base = _resume_base_payload(context, act, day_session, obs)
    return {
        "ok": True,
        "result": base["result"],
        "assistant": assistant_details(act.model_dump(mode="json"), context.inputs),
        "boundary": base["boundary"],
        "changes": base["changes"],
    }


def _next_action_seq(loop: SuspendedLoopState) -> int:
    """@brief 计算搜索恢复后不会与挂起前动作冲突的下一连续动作序号。"""
    seqs = [len(loop.accepted_action_ids)]
    for cid in (loop.action_id, *loop.accepted_action_ids):
        tail = cid.rsplit(":", 1)[-1]
        if tail.isascii() and tail.isdigit():
            seqs.append(int(tail))
    return max(seqs) + 1


def _is_start_pair(ops: tuple[dict[str, Any], ...], index: int) -> bool:
    """@brief 判断当前位置是否为同一回合相邻的两个不同开始工具操作。"""
    if index + 1 >= len(ops):
        return False
    first, second = ops[index]["tool_name"], ops[index + 1]["tool_name"]
    return first in START_TOOLS and second in START_TOOLS and first != second


def _op_request(occurred_at: int, outcome: SandboxOutcome, op: dict[str, Any]) -> tuple[EventDraft, ToolInvocation]:
    """@brief 由待重放操作描述重建 action_requested 草稿与 ToolInvocation。"""
    req_sha = sha256_json({"tool_name": op["tool_name"], "request": op["request"]})
    req_data: dict[str, Any] = {"tool_name": op["tool_name"], "request": op["request"], "request_sha256": req_sha}
    if op.get("note") is not None:
        req_data["self_note"] = op["note"]
    req_draft = EventDraft(
        event_id=op["requested_event_id"], event_type="action_requested", occurred_at=occurred_at,
        agent_id=outcome.agent_id, wakeup_id=outcome.wakeup_id, action_id=op["action_id"],
        caused_by=[outcome.observation_event_id], visibility="agent", source_kind="model", data=req_data,
    )
    inv = ToolInvocation(outcome.agent_id, outcome.wakeup_id, op["action_id"], op["tool_name"],
                         op["request"], req_sha, req_draft.event_id, op["observation"], op.get("note"))
    return req_draft, inv


def _partition_drafts(outcome: SandboxOutcome) -> tuple[list[EventDraft], tuple[EventDraft, ...]]:
    """@brief 将沙盒证据草稿拆分为重放前保留的证据及本地已拒绝记录，与全量原始草稿。"""
    op_ids = {op["requested_event_id"] for op in outcome.action_operations}
    op_ids.update(op["accepted_event_id"] for op in outcome.action_operations)
    op_ids.update(op["result_event_id"] for op in outcome.action_operations)
    kept: list[EventDraft] = []
    for draft in outcome.evidence_drafts:
        if draft.event_id in op_ids or draft.event_type in {"environment_event", "action_accepted"}:
            continue
        if draft.event_type == "action_result" and draft.data.get("status") != ActionStatus.REJECTED.value:
            continue
        kept.append(draft)
    return kept, outcome.evidence_drafts


def _conflict_drafts(
    context: EngineContext,
    state: WorldState,
    outcome: SandboxOutcome,
    conflict: BusinessRuleError,
) -> list[EventDraft]:
    """@brief 为因跨人物资源冲突被回滚的操作补写行动请求、行动拒绝与反馈结果草稿。"""
    guidance = rejection_guidance(conflict)
    emitted: list[EventDraft] = []
    now = outcome.observation_payload.get("current_time", outcome.state.current_time)
    ops = outcome.action_operations
    paired = len(ops) == 2 and {op["tool_name"] for op in ops} == set(START_TOOLS)
    group_causes = [op["requested_event_id"] for op in ops]
    for op in ops:
        req_draft, inv = _op_request(now, outcome, op)
        spec = ActionRecordSpec(outcome.wakeup_id, inv.action_id, inv.tool_name,
                                inv.request_sha256, req_draft.event_id)
        result = ActionResult(
            action_id=inv.action_id, agent_id=outcome.agent_id, status=ActionStatus.REJECTED,
            occurred_at=now, message=guidance["reason"], error_code=str(conflict), data=guidance,
        )
        causes = group_causes if paired else [req_draft.event_id]
        emitted.extend([req_draft, _rejected_draft(context, state, spec, (result, guidance, causes)),
                        _result_draft_with_causes(spec, result, "action_result", causes)])
    return emitted


def _conflict_rollback(before: WorldState, agent_id: int) -> WorldState:
    """@brief 回滚冲突人物的世界更改，清除挂起状态并安排同一刻带拒绝反馈重入。"""
    agent = before.agents[agent_id]
    reasons = list(agent.pending_wake_reasons)
    if "rejection_feedback" not in reasons:
        reasons.append("rejection_feedback")
    updated = agent.model_copy(
        update={"suspended_loop": None, "next_decision_at": before.current_time, "pending_wake_reasons": reasons},
        deep=True,
    )
    return _put_agent(before, updated)


def _validate_staged_outcome(
    item: ContentFilterOutcome,
    batch: Mapping[str, ContentFilterOutcome],
    existing: Mapping[str, ContentFilterOutcome],
) -> None:
    """@brief 校验单条待暂存内容过滤结果的键非空无重复与 mode/selected_ids 自洽。"""
    if not isinstance(item, ContentFilterOutcome) or not item.task_key or not item.task_key.strip():
        _LOGGER.error("Staged content filter outcome task_key must not be empty")
        raise ProtocolError("Staged content filter outcome task_key must not be empty")
    if item.task_key in batch or item.task_key in existing:
        _LOGGER.error("Duplicate staged content filter task_key: %s", item.task_key)
        raise ProtocolError(f"Duplicate staged content filter task_key: {item.task_key}")
    try:
        validate_content_filter_selection(item.mode, item.selected_ids)
    except ValueError as error:
        _LOGGER.error("Invalid staged content filter selection for %s: %s", item.task_key, error)
        raise ProtocolError(str(error)) from error


def _collect_filter_drafts(context: EngineContext, outcome: SandboxOutcome, now: int) -> list[EventDraft]:
    """@brief 在重放前提取本人物全部关联内容过滤模型草稿并将占位时间戳 0 覆写为当前世界时钟。"""
    collected: list[EventDraft] = []
    for op in outcome.action_operations:
        staged = context.staged_content_filters.get(f"interact:{op['action_id']}")
        if staged is None:
            continue
        for draft in staged.evidence_drafts:
            collected.append(draft.model_copy(update={"occurred_at": now}) if draft.occurred_at == 0 else draft)
    return collected


def _apply_prelude_relaxation(staged: WorldState, agent_id: int, drafts: Sequence[EventDraft]) -> WorldState:
    """@brief 在重放已受理操作后同步保留同唤醒前期被拒动作产生的放松需要脉冲差额。"""
    delta = sum(
        float(flow["amount"])
        for draft in drafts
        if draft.event_type == "action_result"
        for flow in draft.data.get(RESOURCE_FLOWS_FIELD, ())
        if flow.get("resource") == "relaxation_need"
    )
    if not delta:
        return staged
    agent = staged.agents[agent_id]
    body = agent.body.model_copy(update={"relaxation_need": min(1.0, max(0.0, agent.body.relaxation_need + delta))})
    return _put_agent(staged, agent.model_copy(update={"body": body}, deep=True))
