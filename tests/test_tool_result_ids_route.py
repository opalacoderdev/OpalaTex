"""Tool results keep their ``tool_call_id`` on every route, ``ollama_chat/`` included.

LiteLLM's ``ollama_chat/`` transform used to drop ``id`` from assistant tool
calls while forwarding ``tool_call_id`` on tool results; mistral-large-4 on
ollama.com rejected that half-id shape with ``Unexpected tool call id <id> in
tool results``. The agent blocks then stripped the ids from the results too.
LiteLLM 1.109.0 keeps the call ids (the minimum OpalaTex requires), so the pair
now travels intact and the results are no longer altered.
"""
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from litellm.llms.ollama.chat.transformation import OllamaChatConfig

from agenticblocks.blocks.llm.agent import LLMAgentBlock
from agenticblocks.blocks.llm.memgpt_agent import MemGPTAgentBlock


def _history(user_content='Times?'):
    return [
        {'role': 'system', 'content': 'System'},
        {'role': 'user', 'content': user_content},
        {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'call-a', 'type': 'function', 'function': {'name': 'get_time', 'arguments': '{"tz": "UTC"}'}},
            {'id': 'call-b', 'type': 'function', 'function': {'name': 'get_time', 'arguments': '{"tz": "Asia/Tokyo"}'}},
        ]},
        {'role': 'tool', 'tool_call_id': 'call-a', 'name': 'get_time', 'content': '12:00'},
        {'role': 'tool', 'tool_call_id': 'call-b', 'name': 'get_time', 'content': '21:00'},
    ]


async def _sent(agent_class, model, history, monkeypatch):
    provider = AsyncMock(return_value=SimpleNamespace(choices=[]))
    monkeypatch.setattr('litellm.acompletion', provider)
    agent = agent_class(name='test', model=model, use_shared_router=False)
    await agent._acompletion(history)
    return provider.call_args.kwargs['model'], provider.call_args.kwargs['messages']


@pytest.mark.parametrize('agent_class', [LLMAgentBlock, MemGPTAgentBlock])
@pytest.mark.parametrize('model', [
    'ollama_chat/mistral-large-4:cloud',
    'ollama/mistral-large-4:cloud',
    'openai/gpt-test',
    'gemini/gemini-test',
])
@pytest.mark.asyncio
async def test_every_route_keeps_result_ids(agent_class, model, monkeypatch):
    history = _history()
    original = copy.deepcopy(history)
    _, sent = await _sent(agent_class, model, history, monkeypatch)
    assert sent[2] == original[2]
    assert [m.get('tool_call_id') for m in sent if m['role'] == 'tool'] == ['call-a', 'call-b']
    assert [m['content'] for m in sent if m['role'] == 'tool'] == ['12:00', '21:00']
    assert history == original


@pytest.mark.asyncio
async def test_image_reroute_to_openai_compatible_route_keeps_ids(monkeypatch):
    image = [{'type': 'text', 'text': 'Times?'},
             {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA=='}}]
    model, sent = await _sent(LLMAgentBlock, 'ollama_chat/vision-test', _history(image), monkeypatch)
    assert model == 'ollama/vision-test'
    assert [m.get('tool_call_id') for m in sent if m['role'] == 'tool'] == ['call-a', 'call-b']


@pytest.mark.parametrize('agent_class', [LLMAgentBlock, MemGPTAgentBlock])
@pytest.mark.asyncio
async def test_ollama_chat_wire_pairs_every_result_with_its_call(agent_class, monkeypatch):
    """What reaches Ollama: ids on both sides, never on one side only.

    Pins the LiteLLM behavior the minimum version (1.109.0) guarantees. If a
    LiteLLM release drops the call ids again, this fails before a Mistral-format
    backend starts rejecting every tool round.
    """
    model, sent = await _sent(agent_class, 'ollama_chat/mistral-large-4:cloud', _history(), monkeypatch)
    body = OllamaChatConfig().transform_request(model, sent, {}, {}, {})
    assistant = next(m for m in body['messages'] if m['role'] == 'assistant')
    results = [m for m in body['messages'] if m['role'] == 'tool']
    assert [call.get('id') for call in assistant['tool_calls']] == ['call-a', 'call-b']
    assert [m.get('tool_call_id') for m in results] == ['call-a', 'call-b']
