"""Select the Python execution engine without changing business tools or APIs.

LangGraph owns execution. MAF message/context classes are only a compatibility
boundary for the existing, independently tested middleware and tool metadata.
No MAF Agent.run() or workflow executor is called by the LangGraph engine.
"""

from __future__ import annotations

from typing import Any, Protocol

from shared.config import settings


class AgentLike(Protocol):
    name: str

    def run(self, messages: Any, *, stream: bool = False, **kwargs: Any) -> Any: ...


def Agent(**kwargs: Any) -> AgentLike:  # noqa: N802 - matches the existing factory API
    if settings.AGENT_FRAMEWORK == "langgraph":
        from shared.langgraph_agent import LangGraphAgent

        return LangGraphAgent(**kwargs)
    from agent_framework import Agent as MAFAgent

    return MAFAgent(**kwargs)


def create_langchain_model() -> Any:
    """Configure LangChain providers from the same root .env as the MAF stack."""
    from langchain_openai import AzureChatOpenAI, ChatOpenAI

    from shared.factory import _validate_azure, _validate_openai

    if settings.LLM_PROVIDER == "azure":
        _validate_azure()
        return AzureChatOpenAI(
            azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
            api_key=settings.AZURE_OPENAI_KEY,
            azure_deployment=settings.AZURE_OPENAI_DEPLOYMENT,
            api_version=settings.AZURE_OPENAI_API_VERSION,
            temperature=settings.LLM_TEMPERATURE,
        )
    if settings.LLM_PROVIDER == "openai":
        _validate_openai()
        return ChatOpenAI(
            model=settings.LLM_MODEL,
            api_key=settings.OPENAI_API_KEY,
            base_url=settings.LLM_BASE_URL or None,
            temperature=settings.LLM_TEMPERATURE,
            stream_usage=True,
        )
    raise ValueError(
        "The MAF replay fixture format is not a LangChain model provider. "
        "Use AGENT_FRAMEWORK=maf for existing replay evals, or supply a "
        "LangChain chat model to LangGraphAgent for offline graph tests."
    )
