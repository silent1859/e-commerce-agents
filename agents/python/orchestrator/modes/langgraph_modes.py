"""Native LangGraph implementations of all five public orchestration modes.

Business tools, prompts, A2A endpoints and OrchestrationEvent stay shared with
the reference backend. Graph execution/checkpointing belong to LangGraph.
"""

from __future__ import annotations

import json
import operator
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from orchestrator.events import OrchestrationEvent
from orchestrator.modes.base import ModeCapabilities, RunContext
from orchestrator.modes.tool_router import ToolRouterMode
from shared.config import settings
from shared.context import current_session_id, current_user_email, current_user_role


@asynccontextmanager
async def resume_lock(thread_id: str) -> AsyncIterator[None]:
    """Serialize approvals across HTTP workers with a Postgres advisory lock."""
    from shared.db import get_pool

    try:
        pool = get_pool()
    except RuntimeError:
        yield  # Offline graph callers have no application database.
        return
    async with pool.acquire() as conn:
        key = f"langgraph-resume:{thread_id}"
        await conn.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", key)
        try:
            yield
        finally:
            await conn.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", key)


@asynccontextmanager
async def checkpoint_store() -> AsyncIterator[AsyncSqliteSaver]:
    path = Path(settings.LANGGRAPH_CHECKPOINT_DB)
    if not path.is_absolute():
        from shared.config import _REPO_ROOT

        path = _REPO_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        yield saver


async def _mirror_checkpoint(checkpoint_id: str, thread_id: str, name: str) -> None:
    """Keep the existing runs/approval UI linked to LangGraph's durable store."""
    from shared.db import get_pool

    try:
        pool = get_pool()
    except RuntimeError:
        return  # Graph-only tests/scripts have no application database.
    await pool.execute(
        """INSERT INTO workflow_checkpoints (checkpoint_id, workflow_name, payload, session_id)
           VALUES ($1, $2, $3::jsonb, $4) ON CONFLICT (checkpoint_id) DO NOTHING""",
        checkpoint_id,
        name,
        json.dumps({"framework": "langgraph", "thread_id": thread_id}),
        thread_id,
    )


def _node(name: str, fn: Callable[[Any], Awaitable[dict]]) -> Callable[[Any], Awaitable[dict]]:
    async def run(state: Any) -> dict:
        writer = get_stream_writer()
        writer({"kind": "node_enter", "node_id": name})
        update = await fn(state)
        writer({"kind": "node_exit", "node_id": name})
        return update

    return run


class ResearchState(TypedDict, total=False):
    product_id: str
    reviews: dict
    stock: dict
    price_history: dict
    shipping: dict
    text: str
    completed_steps: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]


class ReturnState(TypedDict, total=False):
    owner: str
    owner_role: str
    session_id: str
    order_id: str
    order_total: float
    reason: str
    eligible: bool
    approved: bool
    refund_amount: float
    return_id: str
    replacements: list[dict]
    discount: dict
    text: str
    completed_steps: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]


class LangGraphWorkflowMode:
    name: str
    label: str
    description: str
    capabilities = ModeCapabilities(streams=True, supports_checkpoints=True, is_graph=True)

    def __init__(self, tools: dict[str, Any] | None = None) -> None:
        self._tools = tools

    async def _stream(self, graph: Any, initial: Any, config: dict[str, Any]) -> AsyncIterator[OrchestrationEvent]:
        pending: Any = None
        async for kind, data in graph.astream(initial, config=config, stream_mode=["updates", "custom"]):
            if kind == "custom":
                yield OrchestrationEvent(**data)
            elif "__interrupt__" in data:
                pending = data["__interrupt__"][0]
                yield OrchestrationEvent(
                    kind="request_info", node_id="hitl_gate", payload={"request_id": pending.id, "data": pending.value}
                )
        snapshot = await graph.aget_state(config)
        checkpoint_id = snapshot.config["configurable"]["checkpoint_id"]
        thread_id = config["configurable"]["thread_id"]
        await _mirror_checkpoint(checkpoint_id, thread_id, self.name)
        yield OrchestrationEvent(
            kind="checkpoint", payload={"checkpoint_id": checkpoint_id, "workflow_name": self.name}
        )
        state = snapshot.values
        text = state.get("text") or "; ".join(state.get("errors", []))
        if pending:
            text = f"Return for order {state['order_id']} needs approval before any return is created."
        yield OrchestrationEvent(
            kind="run_completed",
            payload={
                "text": text,
                "agents_involved": state.get("completed_steps", []),
                "pending_approval": pending is not None,
                "request_id": f"{thread_id}:{pending.id}" if pending else None,
                "latest_checkpoint_id": checkpoint_id,
                "framework": "langgraph",
            },
        )


class LangGraphPrePurchaseMode(LangGraphWorkflowMode):
    name = "workflow:pre-purchase"
    label = "Pre-Purchase Research (LangGraph)"
    description = "LangGraph parallel reviews/stock/prices, followed by shipping and synthesis."

    def _resolve_tools(self) -> dict[str, Any]:
        from orchestrator.modes.workflow_mode import PrePurchaseMode

        return self._tools if self._tools is not None else PrePurchaseMode()._resolve_tools()

    def build_graph(self, saver: Any) -> Any:
        tools = self._resolve_tools()
        graph = StateGraph(ResearchState)

        async def fan_out(state: ResearchState) -> dict:
            return {}

        def gather(key: str, tool_name: str, **extra: Any) -> Any:
            async def run(state: ResearchState) -> dict:
                try:
                    result = await tools[tool_name](product_id=state["product_id"], **extra)
                    return {key: result, "completed_steps": [key]}
                except Exception as exc:
                    return {"errors": [f"{key}: {exc}"]}

            return run

        async def shipping(state: ResearchState) -> dict:
            if not state.get("stock", {}).get("in_stock"):
                return {"errors": ["shipping: skipped, product is out of stock"]}
            return await gather("shipping", "estimate_shipping", destination_region="east")(state)

        async def synthesis(state: ResearchState) -> dict:
            from workflows.pre_purchase import ResearchState as LegacyState
            from workflows.pre_purchase import _build_recommendation

            # Formatting is shared; the old workflow executor is never run.
            values = {key: value for key, value in state.items() if key != "text"}
            return {"text": _build_recommendation(LegacyState(**values))}

        graph.add_node("fan_out", _node("fan_out", fan_out))
        graph.add_node("reviews", _node("reviews", gather("reviews", "analyze_sentiment")))
        graph.add_node("stock", _node("stock", gather("stock", "check_stock")))
        graph.add_node("price_history", _node("price_history", gather("price_history", "get_price_history", days=90)))
        graph.add_node("merge_and_ship", _node("merge_and_ship", shipping))
        graph.add_node("synthesis", _node("synthesis", synthesis))
        graph.add_edge(START, "fan_out")
        for name in ("reviews", "stock", "price_history"):
            graph.add_edge("fan_out", name)
        graph.add_edge(["reviews", "stock", "price_history"], "merge_and_ship")
        graph.add_edge("merge_and_ship", "synthesis")
        graph.add_edge("synthesis", END)
        return graph.compile(checkpointer=saver)

    async def run(self, message: str, ctx: RunContext) -> AsyncIterator[OrchestrationEvent]:
        from orchestrator.modes.workflow_mode import _resolve_product_id

        product_id, error = await _resolve_product_id(message)
        if error:
            yield OrchestrationEvent(kind="error", payload={"message": error})
            yield OrchestrationEvent(kind="run_completed", payload={"text": error, "agents_involved": []})
            return
        async with checkpoint_store() as saver:
            graph = self.build_graph(saver)
            async for event in self._stream(
                graph, {"product_id": product_id}, {"configurable": {"thread_id": str(uuid4())}}
            ):
                yield event

    def graph_mermaid(self) -> str:
        from orchestrator.modes.workflow_mode import PrePurchaseMode

        return PrePurchaseMode().graph_mermaid()


class LangGraphReturnReplaceMode(LangGraphWorkflowMode):
    name = "workflow:return-replace"
    label = "Return & Replace (LangGraph + approval)"
    description = "LangGraph return eligibility, interrupt BEFORE mutation, durable resume, and replacement search."
    capabilities = ModeCapabilities(streams=True, supports_hitl=True, supports_checkpoints=True, is_graph=True)

    def _resolve_tools(self) -> dict[str, Any]:
        from orchestrator.modes.workflow_mode import ReturnReplaceMode

        return self._tools if self._tools is not None else ReturnReplaceMode()._resolve_tools()

    def build_graph(self, saver: Any) -> Any:
        tools = self._resolve_tools()
        graph = StateGraph(ReturnState)

        async def eligibility(state: ReturnState) -> dict:
            result = await tools["check_return_eligibility"](order_id=state["order_id"])
            if not result.get("eligible"):
                return {"eligible": False, "errors": [result.get("error") or result.get("reason", "Not eligible")]}
            return {"eligible": True, "completed_steps": ["check_eligibility"]}

        async def approval(state: ReturnState) -> dict:
            approved = True
            if state["order_total"] > settings.RETURN_HITL_THRESHOLD:
                approved = interrupt({"order_id": state["order_id"], "order_total": state["order_total"]})
            if not isinstance(approved, bool):
                raise ValueError("Approval response must be a boolean")
            update: dict[str, Any] = {"approved": approved, "completed_steps": ["hitl_gate"]}
            if not approved:
                update["errors"] = ["Return rejected by reviewer; no return was created."]
            return update

        async def initiate(state: ReturnState) -> dict:
            result = await tools["initiate_return"](
                order_id=state["order_id"], reason=state["reason"], refund_method="store_credit"
            )
            if "error" in result:
                return {"errors": [str(result["error"])]}
            return {
                "return_id": result["return_id"],
                "refund_amount": float(result.get("refund_amount", state["order_total"])),
                "completed_steps": ["initiate_return"],
            }

        async def replacements(state: ReturnState) -> dict:
            products = await tools["search_products"](max_price=state["refund_amount"] * 1.2, min_rating=4.0, limit=5)
            return {"replacements": products, "completed_steps": ["search_replacements"]}

        async def discount(state: ReturnState) -> dict:
            tier = await tools["get_loyalty_tier"]()
            return {"discount": tier, "completed_steps": ["apply_discount"]}

        async def finalize(state: ReturnState) -> dict:
            return {
                "text": f"Return {state['return_id']} initiated for order {state['order_id']}.",
                "completed_steps": ["finalize"],
            }

        for name, fn in (
            ("check_eligibility", eligibility),
            ("hitl_gate", approval),
            ("initiate_return", initiate),
            ("search_replacements", replacements),
            ("apply_discount", discount),
            ("finalize", finalize),
        ):
            graph.add_node(name, _node(name, fn))
        graph.add_edge(START, "check_eligibility")
        graph.add_conditional_edges("check_eligibility", lambda s: "hitl_gate" if s.get("eligible") else END)
        graph.add_conditional_edges("hitl_gate", lambda s: "initiate_return" if s.get("approved") else END)
        graph.add_conditional_edges("initiate_return", lambda s: END if s.get("errors") else "search_replacements")
        graph.add_edge("search_replacements", "apply_discount")
        graph.add_edge("apply_discount", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile(checkpointer=saver)

    async def run(self, message: str, ctx: RunContext) -> AsyncIterator[OrchestrationEvent]:
        from orchestrator.modes.workflow_mode import _resolve_order

        email = current_user_email.get()
        if not email:
            yield OrchestrationEvent(
                kind="run_completed", payload={"text": "Sign in to request a return.", "agents_involved": []}
            )
            return
        order_id, total, error = await _resolve_order(message)
        if error:
            yield OrchestrationEvent(kind="error", payload={"message": error})
            yield OrchestrationEvent(kind="run_completed", payload={"text": error, "agents_involved": []})
            return
        thread_id = str(uuid4())
        initial: ReturnState = {
            "owner": email,
            "owner_role": current_user_role.get(),
            "session_id": current_session_id.get() or thread_id,
            "order_id": order_id,
            "order_total": total or 0.0,
            "reason": message,
        }
        async with checkpoint_store() as saver:
            async for event in self._stream(
                self.build_graph(saver), initial, {"configurable": {"thread_id": thread_id}}
            ):
                yield event

    async def resume(self, *, checkpoint_id: str, request_id: str, approved: bool) -> AsyncIterator[OrchestrationEvent]:
        thread_id, _ = request_id.split(":", 1)
        async with resume_lock(thread_id):
            async for event in self._resume(checkpoint_id=checkpoint_id, request_id=request_id, approved=approved):
                yield event

    async def _resume(
        self, *, checkpoint_id: str, request_id: str, approved: bool
    ) -> AsyncIterator[OrchestrationEvent]:
        if not isinstance(approved, bool):
            raise ValueError("Approval response must be a boolean")
        thread_id, interrupt_id = request_id.split(":", 1)
        config = {"configurable": {"thread_id": thread_id}}
        async with checkpoint_store() as saver:
            graph = self.build_graph(saver)
            snapshot = await graph.aget_state(config)
            if snapshot.config is None or snapshot.config["configurable"].get("checkpoint_id") != checkpoint_id:
                raise ValueError("Checkpoint is missing, stale, or has already been resumed")
            if not any(item.id == interrupt_id for task in snapshot.tasks for item in task.interrupts):
                raise ValueError("No matching pending interrupt")
            state = snapshot.values
            if current_user_email.get() != state["owner"] and current_user_role.get() != "admin":
                raise PermissionError("This workflow belongs to a different user")
            # Approved tools must execute under the original customer identity,
            # not the reviewing administrator's identity. Restore on every exit.
            email_token = current_user_email.set(state["owner"])
            role_token = current_user_role.set(state["owner_role"])
            session_token = current_session_id.set(state["session_id"])
            try:
                async for event in self._stream(graph, Command(resume={interrupt_id: approved}), config):
                    yield event
            finally:
                current_user_email.reset(email_token)
                current_user_role.reset(role_token)
                current_session_id.reset(session_token)

    def graph_mermaid(self) -> str:
        return (
            "graph LR\n  check_eligibility --> hitl_gate\n  hitl_gate --> initiate_return\n"
            "  initiate_return --> search_replacements\n  search_replacements --> apply_discount\n"
            "  apply_discount --> finalize\n"
        )


class LangGraphHandoffMode:
    name = "handoff"
    label = "Handoff (LangGraph)"
    description = "LangGraph routes to one A2A specialist using an explicit conditional edge."
    capabilities = ModeCapabilities(streams=True, supports_hitl=True, is_graph=True)

    async def run(self, message: str, ctx: RunContext) -> AsyncIterator[OrchestrationEvent]:
        from agent_framework import tool
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        from orchestrator.agent import call_specialist_agent
        from orchestrator.prompts import get_system_prompt
        from shared.agent_factory import create_chat_client
        from shared.factory import get_agent_registry
        from shared.langgraph_agent import LangGraphAgent
        from shared.middleware import build_specialist_middleware

        names = list(get_agent_registry())
        if not names:
            raise ValueError("AGENT_REGISTRY must contain specialists for handoff mode")

        @tool(name="select_specialist", description="选择一位专家：" + ", ".join(names))
        async def select_specialist(agent: str) -> str:
            return agent

        class HandoffState(TypedDict, total=False):
            target: str
            text: str

        async def route(state: HandoffState) -> dict:
            router = LangGraphAgent(
                client=create_chat_client(),
                name="handoff-router",
                tools=[select_specialist],
                middleware=build_specialist_middleware(),
                single_turn=True,
                tool_choice="select_specialist",
            )
            answer = await router.run(
                [
                    SystemMessage(content=get_system_prompt(current_user_role.get() or "customer")),
                    *[
                        HumanMessage(content=m["content"]) if m["role"] == "user" else AIMessage(content=m["content"])
                        for m in ctx.history
                    ],
                    HumanMessage(content=message),
                ]
            )
            calls = answer.additional_properties.get("tool_calls", [])
            if not calls:
                raise ValueError(answer.text or "The router did not select a specialist")
            target = calls[0]["args"]["agent"]
            if target not in names:
                raise ValueError("Model selected an unknown specialist")
            get_stream_writer()({"kind": "handoff", "node_id": target, "payload": {"target": target}})
            return {"target": target}

        def specialist(name: str) -> Any:
            async def invoke(state: HandoffState) -> dict:
                return {"text": await call_specialist_agent.func(agent_name=name, message=message)}

            return invoke

        graph = StateGraph(HandoffState)
        graph.add_node("orchestrator", _node("orchestrator", route))
        graph.add_edge(START, "orchestrator")
        for name in names:
            graph.add_node(name, _node(name, specialist(name)))
            graph.add_edge(name, END)
        graph.add_conditional_edges("orchestrator", lambda s: s["target"], names)
        compiled = graph.compile()
        final: dict[str, Any] = {}
        async for kind, data in compiled.astream({}, stream_mode=["custom", "updates"]):
            if kind == "custom":
                yield OrchestrationEvent(**data)
            else:
                for update in data.values():
                    final.update(update)
        yield OrchestrationEvent(
            kind="run_completed",
            payload={
                "text": final.get("text", ""),
                "agents_involved": ["orchestrator", final.get("target", "")],
            },
        )

    def graph_mermaid(self) -> str | None:
        return None  # Dynamic A2A registry determines the edges.


class LangGraphGroupChatMode:
    name = "group-chat"
    label = "Group Chat (LangGraph)"
    description = "LangGraph sequential price/quality panel followed by moderator synthesis."
    capabilities = ModeCapabilities(streams=True, is_graph=True)

    async def run(self, message: str, ctx: RunContext) -> AsyncIterator[OrchestrationEvent]:
        from orchestrator.modes.group_chat_mode import _make_agent_responder
        from shared.grounding.ledger import reset_grounding_ledger

        reset_grounding_ledger()

        class DebateState(TypedDict, total=False):
            transcript: Annotated[list[dict], operator.add]

        from orchestrator.modes.group_chat_mode import _PANEL_PROMPTS

        graph = StateGraph(DebateState)
        participants = [*_PANEL_PROMPTS, "moderator"]

        def speaker(name: str) -> Any:
            responder = _make_agent_responder(name, _PANEL_PROMPTS[name]) if name != "moderator" else None

            async def run(state: DebateState) -> dict:
                if responder is None:
                    from workflows.group_chat import GroupChatState, _default_synthesis

                    text = _default_synthesis(GroupChatState(question=message, transcript=state.get("transcript", [])))
                else:
                    text = await responder(message, state.get("transcript", []))
                return {"transcript": [{"speaker": name, "text": text}]}

            return run

        for name in participants:
            graph.add_node(name, _node(name, speaker(name)))
        graph.add_edge(START, participants[0])
        for before, after in zip(participants, participants[1:]):
            graph.add_edge(before, after)
        graph.add_edge(participants[-1], END)
        transcript: list[dict] = []
        async for kind, data in graph.compile().astream({"transcript": []}, stream_mode=["custom", "updates"]):
            if kind == "custom":
                yield OrchestrationEvent(**data)
            else:
                for update in data.values():
                    transcript.extend(update.get("transcript", []))
        yield OrchestrationEvent(
            kind="run_completed",
            payload={
                "text": transcript[-1]["text"] if transcript else "",
                "agents_involved": participants,
            },
        )

    def graph_mermaid(self) -> str:
        from orchestrator.modes.group_chat_mode import _PANEL_PROMPTS

        return "graph LR\n  " + " --> ".join([*_PANEL_PROMPTS, "moderator"]) + "\n"


class LangGraphToolRouterMode(ToolRouterMode):
    label = "Tool Router (LangGraph)"
    description = "LangGraph model/tool loop; the model selects A2A specialists as needed."
    capabilities = ModeCapabilities(streams=True, supports_hitl=True, is_graph=True)

    def graph_mermaid(self) -> str:
        return "graph LR\n  model --> tools\n  tools --> model\n  model --> done\n"


def modes() -> dict[str, Any]:

    return {
        mode.name: mode
        for mode in (
            LangGraphToolRouterMode(),
            LangGraphHandoffMode(),
            LangGraphPrePurchaseMode(),
            LangGraphReturnReplaceMode(),
            LangGraphGroupChatMode(),
        )
    }
