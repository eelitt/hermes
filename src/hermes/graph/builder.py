from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from hermes.config import Settings, load_settings
from hermes.graph import routing
from hermes.graph.nodes import actor, analyst, planner, researcher
from hermes.graph.state import State
from hermes.llm import get_chat_model
from hermes.mcp_runtime import READ_TOOLS, UPSTREAM_READS, WRITE_TOOLS
from hermes.tracing import node

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph


class RunInput(TypedDict):
    goal: str
    auto_approve: NotRequired[bool]
    deep: NotRequired[bool]
    read_limit: NotRequired[int]


def build_graph(
    tools: list[BaseTool],
    checkpointer: "BaseCheckpointSaver | None" = None,
    *,
    model: Any = None,
    settings: Settings | None = None,
) -> "CompiledStateGraph":
    defaults = load_settings()
    from langgraph.graph import END, START, StateGraph

    limits = settings or defaults
    reads = {tool.name: tool for tool in tools if tool.name in READ_TOOLS | UPSTREAM_READS}
    writes = {tool.name: tool for tool in tools if tool.name in WRITE_TOOLS}
    if tools and "watchlist_list" not in reads:
        raise ValueError("Missing watchlist_list")

    def chat() -> Any:
        nonlocal model
        if model is None:
            model = get_chat_model(limits)
        return model

    async def plan(state: State, config: RunnableConfig) -> dict:
        with node("planner"):
            return await planner.planner(state, chat(), list(reads))

    def budget(state: State) -> Settings:
        limit = state.get("read_limit", limits.max_tool_calls)
        return limits.model_copy(update={"max_tool_calls": limit})

    async def research(state: State) -> dict:
        with node("researcher", research_round=state["research_rounds"] + 1):
            return await researcher.researcher(state, chat(), reads, budget(state))

    async def analyze(state: State, config: RunnableConfig) -> dict:
        with node("analyst", research_round=state["research_rounds"]):
            return await analyst.analyst(
                state, chat(), budget(state), config.get("configurable", {})["thread_id"]
            )

    async def act(state: State, config: RunnableConfig) -> dict:
        with node("actor", phase=state["actor_step"]):
            return await actor.actor(
                state,
                writes,
                limits.tool_timeout_seconds,
                config.get("configurable", {})["thread_id"],
            )

    graph = StateGraph(State, input_schema=RunInput)
    graph.add_node("planner", plan)
    graph.add_node("researcher", research)
    graph.add_node("analyst", analyze)
    graph.add_node("actor", act)
    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", routing.after_planner, ["researcher", END])
    graph.add_conditional_edges("researcher", routing.after_researcher, ["analyst", END])
    graph.add_conditional_edges("analyst", routing.after_analyst, ["researcher", "actor", END])
    if checkpointer is None:
        # Proposal-only graphs cannot durably approve a write.
        graph.add_edge("actor", END)
    else:
        graph.add_conditional_edges("actor", routing.after_actor, ["actor", END])
    return graph.compile(checkpointer=checkpointer)
