"""`on_tool_start` / `on_tool_end`: live tool-call events from both agent blocks.

`ToolCallRecord` says what happened once a run is over; these hooks say it while
it happens, so a host can show which tool an agent is running right now. Only
executed calls produce events, and every start is followed by its end.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from agenticblocks.blocks.llm.agent import AgentInput, LLMAgentBlock, ToolCallEvent
from agenticblocks.blocks.llm.memgpt_agent import MemGPTAgentBlock
from agenticblocks.core.function_block import as_tool


@as_tool(name="divide", description="Divide a by b.")
def divide(a: int, b: int) -> float:
    return a / b


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id, type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _response(content="", tool_calls=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _script(agent, steps):
    replies = iter(steps)

    async def fake_acompletion(_messages, **_kwargs):
        return next(replies)

    agent._acompletion = fake_acompletion


def _recorder():
    events = []
    return events, (lambda e: events.append(("start", e))), (lambda e: events.append(("end", e)))


def test_llm_agent_reports_start_and_end_of_each_executed_call():
    events, on_start, on_end = _recorder()
    agent = LLMAgentBlock(name="t", model="mock/m", system_prompt="s", tools=[divide],
                          max_tool_calls=10, on_tool_start=on_start, on_tool_end=on_end)
    _script(agent, [
        _response("", [_tool_call("c1", "divide", {"a": 4, "b": 2})]),
        _response("", [_tool_call("c2", "divide", {"a": 1, "b": 0})]),
        _response("", [_tool_call("c3", "no_such_tool", {})]),
        _response("done"),
    ])

    asyncio.run(agent.run(AgentInput(prompt="go")))

    assert [(phase, e.call_id, e.tool, e.ok) for phase, e in events] == [
        ("start", "c1", "divide", None), ("end", "c1", "divide", True),
        ("start", "c2", "divide", None), ("end", "c2", "divide", False),
    ]  # the unknown tool was never executed, so it has no events
    assert all(isinstance(e, ToolCallEvent) for _, e in events)
    assert json.loads(events[0][1].arguments) == {"a": 4, "b": 2}
    assert events[1][1].index == 1 and events[3][1].index == 2
    assert "division by zero" in events[3][1].error


def test_async_hooks_are_awaited():
    seen = []

    async def on_start(event):
        await asyncio.sleep(0)
        seen.append(event.phase)

    agent = LLMAgentBlock(name="t", model="mock/m", system_prompt="s", tools=[divide],
                          max_tool_calls=10, on_tool_start=on_start, on_tool_end=on_start)
    _script(agent, [_response("", [_tool_call("c1", "divide", {"a": 4, "b": 2})]), _response("ok")])

    asyncio.run(agent.run(AgentInput(prompt="go")))

    assert seen == ["start", "end"]


def test_memgpt_reports_calls_of_a_concurrent_group():
    events, on_start, on_end = _recorder()

    @as_tool(name="slow", description="Wait.", concurrency_safe=True)
    async def slow(tag: str, delay: float) -> str:
        await asyncio.sleep(delay)
        return tag

    agent = MemGPTAgentBlock(name="m", system_prompt="s", tools=[slow], max_heartbeats=5,
                             on_tool_start=on_start, on_tool_end=on_end)
    _script(agent, [
        _response("", [_tool_call("a", "slow", {"tag": "a", "delay": 0.05}),
                       _tool_call("b", "slow", {"tag": "b", "delay": 0.0})]),
        _response("done"),
    ])

    asyncio.run(agent.run(AgentInput(prompt="go")))

    starts = [e.call_id for phase, e in events if phase == "start"]
    ends = [e.call_id for phase, e in events if phase == "end"]
    assert starts == ["a", "b"]
    assert ends == ["b", "a"]  # ends arrive in the order the calls finish
    assert all(e.ok for phase, e in events if phase == "end")
    assert [e.index for phase, e in events if phase == "start"] == [1, 2]


def test_memgpt_reports_a_failing_call_as_not_ok():
    events, on_start, on_end = _recorder()
    agent = MemGPTAgentBlock(name="m", system_prompt="s", tools=[divide], max_heartbeats=5,
                             on_tool_start=on_start, on_tool_end=on_end)
    _script(agent, [_response("", [_tool_call("c1", "divide", {"a": 1, "b": 0})]), _response("done")])

    asyncio.run(agent.run(AgentInput(prompt="go")))

    end = [e for phase, e in events if phase == "end"][0]
    assert end.ok is False and "division by zero" in end.error


def test_a_failing_hook_propagates():
    def broken(_event):
        raise RuntimeError("hook failed")

    agent = LLMAgentBlock(name="t", model="mock/m", system_prompt="s", tools=[divide],
                          max_tool_calls=10, on_tool_start=broken)
    _script(agent, [_response("", [_tool_call("c1", "divide", {"a": 4, "b": 2})]), _response("ok")])

    with pytest.raises(RuntimeError, match="hook failed"):
        asyncio.run(agent.run(AgentInput(prompt="go")))
