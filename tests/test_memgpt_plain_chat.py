"""MemGPTAgentBlock.plain_chat_without_tools: an agent with no tools is a bare chat.

With the option on and no tools of its own, a request carries only the system
prompt and the conversation: no tool declarations (not even the heartbeat), no
tool_choice and none of the architecture rules. The decision is taken per
request, so tools handed over later bring the whole contract back.
"""
import asyncio
from types import SimpleNamespace

from agenticblocks.blocks.llm.agent import AgentInput
from agenticblocks.blocks.llm.memgpt_agent import HEARTBEAT_TOOL_NAME, MemGPTAgentBlock
from agenticblocks.core.function_block import as_tool


def _answer(content):
    message = SimpleNamespace(content=content, tool_calls=None, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _run(agent):
    sent = []

    async def fake_acompletion(messages, **kwargs):
        sent.append(([dict(m) for m in messages], dict(kwargs)))
        return _answer("Hello!")

    agent._acompletion = fake_acompletion
    output = asyncio.run(agent.run(AgentInput(prompt="hi")))
    return sent, output


@as_tool(name="lookup", description="Look something up.")
def lookup(query: str) -> str:
    return ""


def test_a_toolless_agent_sends_a_bare_chat_request():
    agent = MemGPTAgentBlock(name="chat", system_prompt="Be nice.", plain_chat_without_tools=True)
    sent, output = _run(agent)

    messages, kwargs = sent[0]
    assert messages == [
        {"role": "system", "content": "Be nice."},
        {"role": "user", "content": "hi"},
    ]
    assert "tools" not in kwargs and "tool_choice" not in kwargs
    assert output.response == "Hello!"


def test_a_plain_chat_keeps_the_summary_once_something_was_evicted():
    agent = MemGPTAgentBlock(name="chat", system_prompt="Be nice.", plain_chat_without_tools=True)
    agent.recursive_summary = "We talked about LaTeX."
    messages = agent.build_request_messages()
    assert messages[1] == {
        "role": "system", "content": "Recursive Summary of older messages: We talked about LaTeX.",
    }


def test_the_default_keeps_the_heartbeat_and_rules_without_tools():
    agent = MemGPTAgentBlock(name="chat", system_prompt="Be nice.")
    sent, _ = _run(agent)

    messages, kwargs = sent[0]
    assert "MEMGPT ARCHITECTURE" in messages[0]["content"]
    assert [tool["function"]["name"] for tool in kwargs["tools"]] == [HEARTBEAT_TOOL_NAME]


def test_an_agent_with_tools_keeps_the_whole_contract():
    agent = MemGPTAgentBlock(
        name="chat", system_prompt="Be nice.", tools=[lookup], plain_chat_without_tools=True,
    )
    sent, _ = _run(agent)

    messages, kwargs = sent[0]
    assert "MEMGPT ARCHITECTURE" in messages[0]["content"]
    assert {tool["function"]["name"] for tool in kwargs["tools"]} == {"lookup", HEARTBEAT_TOOL_NAME}


def test_the_decision_follows_the_tools_provider():
    granted = []
    agent = MemGPTAgentBlock(name="chat", system_prompt="Be nice.", plain_chat_without_tools=True)
    agent.tools_provider = lambda: list(granted)

    sent, _ = _run(agent)
    assert "tools" not in sent[0][1]

    granted.append(lookup)
    sent, _ = _run(agent)
    assert "lookup" in {tool["function"]["name"] for tool in sent[0][1]["tools"]}
