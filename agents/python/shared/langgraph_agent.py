"""Native StateGraph tool loop with the application's existing safety pipeline."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from types import SimpleNamespace
from typing import Any

from agent_framework import AgentResponse, ChatResponse, Message
from agent_framework._middleware import (
    AgentContext,
    AgentMiddleware,
    ChatContext,
    ChatMiddleware,
    FunctionInvocationContext,
    FunctionMiddleware,
)
from jsonschema import ValidationError as SchemaValidationError
from jsonschema import validate as validate_schema
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, MessagesState, StateGraph
from pydantic import ValidationError

from shared.config import settings
from shared.function_results import unwrap_function_result


async def pipeline(layers: list[Any], context: Any, terminal: Callable[[], Awaitable[None]]) -> None:
    """Run existing middleware once, in its original order, around a graph node."""

    async def invoke(index: int) -> None:
        if index == len(layers):
            await terminal()
        else:
            await layers[index].process(context, lambda: invoke(index + 1))

    await invoke(0)


def as_messages(messages: Any) -> list[BaseMessage]:
    if isinstance(messages, str):
        return [HumanMessage(content=messages)]
    converted: list[BaseMessage] = []
    for message in messages:
        if isinstance(message, BaseMessage):
            converted.append(message)
            continue
        role = getattr(message, "role", "user")
        text = getattr(message, "text", "") or ""
        converted.append((AIMessage if role == "assistant" else HumanMessage)(content=text))
    return converted


def middleware_messages(messages: list[BaseMessage]) -> list[Message]:
    return [Message(role={"human": "user", "ai": "assistant"}.get(m.type, m.type), contents=[m.text]) for m in messages]


class LangGraphAgent:
    """Agent factory target; each run builds isolated graph state and middleware contexts."""

    def __init__(
        self,
        *,
        client: Any,
        name: str,
        instructions: str = "",
        tools: list[Any] | None = None,
        context_providers: list[Any] | None = None,
        middleware: list[Any] | None = None,
        description: str = "",
        **kwargs: Any,
    ) -> None:
        self.client = client
        self.name = name
        self.description = description
        self.instructions = instructions
        self.tools = tools or []
        self.context_providers = context_providers or []
        self.middleware = middleware or []
        self.default_options = {"tools": self.tools, "instructions": self.instructions}
        self.single_turn = kwargs.get("single_turn", False)
        self.tool_choice = kwargs.get("tool_choice")

    def run(self, messages: Any, *, stream: bool = False, options: Any = None, **kwargs: Any) -> Any:
        if stream:
            return _GraphStream(self, messages)
        return self._execute(messages)

    async def _execute(self, messages: Any, emit: Callable[[str], Awaitable[None]] | None = None) -> AgentResponse:
        incoming = as_messages(messages)
        context = AgentContext(agent=self, messages=middleware_messages(incoming), metadata={})

        async def execute() -> None:
            fragments: list[str] = []
            provider_context = SimpleNamespace(extend_instructions=lambda _source, text: fragments.append(text))
            provider_state: dict[str, Any] = {}
            for provider in self.context_providers:
                await provider.before_run(agent=self, session=None, context=provider_context, state=provider_state)
            instructions = self.instructions
            # Specialist apps are created at process startup, before an inbound
            # identity exists. Recompose their role-specific YAML on each run.
            if self.name in {
                "orchestrator",
                "product-discovery",
                "order-management",
                "pricing-promotions",
                "review-sentiment",
                "inventory-fulfillment",
            }:
                from shared.context import current_user_role
                from shared.prompt_loader import load_prompt

                instructions = load_prompt(self.name, current_user_role.get() or "customer")
            prompt = "\n\n".join([instructions, *fragments])
            async with AsyncExitStack() as stack:
                tools: list[Any] = []
                for item in self.tools:
                    if hasattr(item, "func"):
                        tools.append(item)
                    else:
                        # MCP tools remain transport adapters; LangGraph executes
                        # their discovered functions through the same safety node.
                        connected = await stack.enter_async_context(item)
                        tools.extend(connected.functions)
                graph = self._build_graph(tools, prompt, emit)
                result = await graph.ainvoke(
                    {"messages": incoming},
                    config={"recursion_limit": settings.LANGGRAPH_RECURSION_LIMIT},
                )
            final = result["messages"][-1]
            usage = result.get("usage", {})
            context.result = AgentResponse(
                messages=[Message(role="assistant", contents=[final.text])],
                usage_details=usage,
                additional_properties={"framework": "langgraph", "tool_calls": getattr(final, "tool_calls", [])},
            )
            for provider in self.context_providers:
                await provider.after_run(agent=self, session=None, context=provider_context, state=provider_state)

        await pipeline([m for m in self.middleware if isinstance(m, AgentMiddleware)], context, execute)
        return context.result

    def _build_graph(self, tools: list[Any], prompt: str, emit: Any = None) -> Any:
        # Functions are validated against their original Pydantic schema; the
        # decorated body retains ownership, role and idempotency checks.
        by_name = {tool.name: tool for tool in tools}
        if len(by_name) != len(tools):
            raise ValueError("Duplicate tool names in LangGraph agent")
        schemas = [
            StructuredTool(
                name=t.name,
                description=t.description or t.name,
                args_schema=t.input_model or t.parameters(),
                coroutine=t.func,
            )
            for t in tools
        ]
        bind_options = {"tool_choice": self.tool_choice} if self.tool_choice else {}
        model = self.client.bind_tools(schemas, **bind_options) if schemas else self.client
        usage: dict[str, int] = {}
        run_cost = 0.0
        invocations: dict[str, int] = {}

        class AgentState(MessagesState):
            usage: dict[str, int]

        async def model_node(state: AgentState) -> dict[str, Any]:
            nonlocal run_cost
            from shared.guardrails.cost_budget_middleware import current_run_cost_usd

            source = ([SystemMessage(content=prompt)] if prompt else []) + state["messages"]
            chat_context = ChatContext(
                client=self.client, messages=middleware_messages(source), options={}, metadata={}
            )
            original: AIMessage | None = None
            original_text = ""

            async def completion() -> None:
                nonlocal original, original_text
                # Middleware may redact the text. Preserve LangChain tool-call
                # metadata while replacing only the text it actually changed.
                cleaned = [
                    m.model_copy(update={"content": safe.text}) if m.text != safe.text else m
                    for m, safe in zip(source, chat_context.messages, strict=True)
                ]
                if emit is None:
                    original = await model.ainvoke(cleaned)
                else:
                    assembled: Any = None
                    enforce = settings.OUTPUT_MODERATION_MODE == "enforce" or settings.GROUNDING_MODE == "enforce"
                    async for chunk in model.astream(cleaned):
                        assembled = chunk if assembled is None else assembled + chunk
                        if chunk.text and not enforce:
                            await emit(chunk.text)
                    if assembled is None:
                        raise RuntimeError("Model returned an empty stream")
                    from langchain_core.messages import message_chunk_to_message

                    original = message_chunk_to_message(assembled)
                original_text = original.text
                meta = original.usage_metadata or {}
                turn_usage = {
                    "input_token_count": meta.get("input_tokens", 0),
                    "output_token_count": meta.get("output_tokens", 0),
                }
                for key, count in turn_usage.items():
                    usage[key] = usage.get(key, 0) + count
                chat_context.result = ChatResponse(
                    messages=[Message(role="assistant", contents=[original_text])], usage_details=turn_usage
                )

            # Graph nodes execute in child tasks: explicitly carry cost between
            # model nodes instead of depending on ContextVar writes bubbling up.
            current_run_cost_usd.set(run_cost)
            await pipeline([m for m in self.middleware if isinstance(m, ChatMiddleware)], chat_context, completion)
            run_cost = current_run_cost_usd.get() or 0.0
            text = chat_context.result.text or ""
            answer = original if original is not None and text == original_text else AIMessage(content=text)
            if (
                emit is not None
                and settings.GROUNDING_MODE != "enforce"
                and (original is None or settings.OUTPUT_MODERATION_MODE == "enforce")
            ):
                if text:
                    await emit(text)
            return {"messages": [answer], "usage": dict(usage)}

        async def tool_node(state: AgentState) -> dict[str, Any]:
            results: list[ToolMessage] = []
            for call in state["messages"][-1].tool_calls:
                tool = by_name.get(call["name"])
                if tool is None:
                    value: Any = {"error": "unknown_tool", "tool": call["name"]}
                else:
                    try:
                        if tool.input_model is not None:
                            args = tool.input_model.model_validate(call["args"]).model_dump()
                        else:
                            # MCP advertises JSON Schema rather than a Pydantic
                            # class. Keep that schema for both binding/validation.
                            validate_schema(call["args"], tool.parameters())
                            args = dict(call["args"])
                        reserved = {name for name in inspect.signature(tool.func).parameters if name.startswith("_")}
                        context_name = getattr(tool, "_context_parameter_name", None)
                        if reserved.intersection(args) or (context_name and context_name in args):
                            raise ValueError("Tool arguments contain reserved runtime parameters")
                    except (ValidationError, SchemaValidationError, ValueError) as exc:
                        results.append(
                            ToolMessage(
                                content=json.dumps({"error": "invalid_tool_arguments", "detail": str(exc)}),
                                tool_call_id=call["id"],
                            )
                        )
                        continue
                    fn_context = FunctionInvocationContext(
                        function=tool, arguments=args, metadata={"agent_name": self.name}
                    )
                    fn_context.agent = self

                    async def invoke() -> None:
                        invocations[tool.name] = invocations.get(tool.name, 0) + 1
                        maximum = getattr(tool, "max_invocations", None)
                        if maximum is not None and invocations[tool.name] > maximum:
                            fn_context.result = {"error": "tool_invocation_limit", "tool": tool.name}
                            return
                        invoke_args = dict(args)
                        if context_name:
                            invoke_args[context_name] = fn_context
                        value = tool.func(**invoke_args)
                        fn_context.result = await value if inspect.isawaitable(value) else value

                    await pipeline(
                        [m for m in self.middleware if isinstance(m, FunctionMiddleware)], fn_context, invoke
                    )
                    value = unwrap_function_result(fn_context.result)
                results.append(ToolMessage(content=json.dumps(value, default=str), tool_call_id=call["id"]))
            return {"messages": results}

        graph = StateGraph(AgentState)
        graph.add_node("model", model_node)
        graph.add_node("tools", tool_node)
        graph.add_edge(START, "model")
        graph.add_conditional_edges(
            "model", lambda s: "tools" if s["messages"][-1].tool_calls and not self.single_turn else END
        )
        graph.add_edge("tools", "model")
        return graph.compile(name=self.name)


class _GraphStream:
    """Streaming facade used by the unchanged A2A and HTTP/SSE routes."""

    def __init__(self, agent: LangGraphAgent, messages: Any) -> None:
        self.agent = agent
        self.messages = messages
        self.final: AgentResponse | None = None
        self._consumed = False

    async def __aiter__(self) -> AsyncIterator[Any]:
        if self._consumed:
            raise RuntimeError("A LangGraph response stream can only be consumed once")
        self._consumed = True
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=100)

        async def work() -> None:
            try:
                self.final = await self.agent._execute(self.messages, queue.put)
            except Exception as exc:
                await queue.put(exc)
            finally:
                if not asyncio.current_task().cancelling():
                    await queue.put(None)

        task = asyncio.create_task(work())
        try:
            while (chunk := await queue.get()) is not None:
                if isinstance(chunk, Exception):
                    raise chunk
                yield SimpleNamespace(text=chunk)
            await task
            # Verification may replace the finalized text; enforcement buffers
            # output until verification so unverified chunks never escape.
            if settings.GROUNDING_MODE == "enforce" and self.final and self.final.text:
                yield SimpleNamespace(text=self.final.text)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def get_final_response(self) -> AgentResponse:
        if self.final is None:
            raise RuntimeError("Consume the stream before requesting its final response")
        return self.final
