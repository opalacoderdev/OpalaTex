"""`CoordinatedTeamBlock`: a coordinator dispatching members over a shared board.

The coordinator is a real `LLMAgentBlock` driven by a scripted provider, so the
team tools are exercised through the same tool loop a model uses; members are
small fakes whose behaviour each test controls.
"""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agenticblocks.blocks.llm.agent import AgentOutput, LLMAgentBlock
from agenticblocks.blocks.patterns.team import (
    Board,
    CoordinatedTeamBlock,
    TeamCharter,
    TeamInput,
    TeamMember,
)


def _call(call_id, name, arguments):
    return SimpleNamespace(id=call_id, type="function",
                           function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))


def _response(content="", tool_calls=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _dispatch(call_id, assignments, view="all"):
    return _response("", [_call(call_id, "dispatch", {"assignments": assignments, "board_view": view})])


def _finish(call_id, result, consensus=True):
    return _response("", [_call(call_id, "finish", {"result": result, "consensus_reached": consensus})])


class FakeMember:
    def __init__(self, behaviour, member, prompts):
        self.behaviour, self.member, self.prompts = behaviour, member, prompts

    async def run(self, input):
        self.prompts.append((self.member.id, input.prompt))
        return AgentOutput(response=await self.behaviour(self.member, input.prompt))


def _team(charter, coordinator_script, behaviour, **kwargs):
    prompts, tool_results, posts = [], [], []

    def coordinator_factory(system_prompt, tools):
        agent = LLMAgentBlock(name="coord", model="mock/m", system_prompt=system_prompt, tools=tools,
                              max_tool_calls=50)
        replies = iter(coordinator_script)

        async def fake(messages, **_kw):
            tool_results[:] = [m["content"] for m in messages if m.get("role") == "tool"]
            await asyncio.sleep(0)  # a provider call always yields to the event loop
            item = next(replies)
            return await item() if callable(item) else item

        agent._acompletion = fake
        return agent

    def member_factory(member, system_prompt, tools):
        assert [t.name for t in tools] == ["read_board"]
        assert member.role in system_prompt
        return FakeMember(behaviour, member, prompts)

    block = CoordinatedTeamBlock(charter=charter, coordinator_factory=coordinator_factory,
                                 member_factory=member_factory, on_post=posts.append, **kwargs)
    return block, prompts, tool_results, posts


def _charter(concurrent=True, **kwargs):
    return TeamCharter(
        goal="Write a correct paragraph.",
        consensus="Done when the reviewer finds no critical error.",
        coordinator=TeamMember(id="coord", role="Editor"),
        members=[
            TeamMember(id="writer", role="Writer", persona="Clear prose.", concurrent=concurrent),
            TeamMember(id="reviewer", role="Reviewer", persona="Strict.", concurrent=concurrent),
        ],
        **kwargs,
    )


async def _echo(member, prompt):
    return f"{member.id} contribution"


def test_a_sequential_dispatch_lets_a_later_member_read_an_earlier_post():
    block, prompts, results, _ = _team(_charter(concurrent=False), [
        _dispatch("d1", [{"member": "writer", "brief": "Write it."},
                         {"member": "reviewer", "brief": "Review the writer's post."}], view="latest"),
        _finish("f1", "Final paragraph."),
    ], _echo)

    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "finished" and out.consensus_reached and out.synthesized
    assert out.result == "Final paragraph."
    assert (out.rounds, out.member_runs) == (1, 2)
    assert [p[0] for p in prompts] == ["writer", "reviewer"]
    assert "writer contribution" in prompts[1][1]  # the reviewer saw the writer's post
    assert "Write it." in prompts[0][1] and "Review the writer's post." not in prompts[0][1]
    authors = [(p.author, p.kind) for p in out.posts]
    assert ("writer", "contribution") in authors and ("reviewer", "contribution") in authors
    assert authors[0] == ("system", "system") and authors[-1] == ("system", "system")


def test_concurrent_members_run_together():
    timeline = []

    async def slow(member, prompt):
        timeline.append(("start", member.id))
        await asyncio.sleep(0.05)
        timeline.append(("end", member.id))
        return member.id

    block, *_ = _team(_charter(), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}, {"member": "reviewer", "brief": "b"}]),
        _finish("f1", "ok"),
    ], slow)

    asyncio.run(block.run(TeamInput()))

    assert timeline[:2] == [("start", "writer"), ("start", "reviewer")]


def test_ending_the_team_stops_running_members_and_asks_for_the_partial_result():
    started = threading.Event()

    async def blocks_forever(member, prompt):
        started.set()
        await asyncio.sleep(60)
        return "never"

    block, _, results, _ = _team(_charter(), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}]),
        _finish("f1", "Partial: the outline only.", consensus=False),
    ], blocks_forever)

    def end_from_another_thread():
        started.wait(5)
        assert block.request_end("The user ended the team.")
        assert not block.request_end("again")  # only the first request counts

    threading.Thread(target=end_from_another_thread).start()
    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "ended_early"
    assert out.synthesized and out.result == "Partial: the outline only."
    assert not out.consensus_reached
    assert any("[TEAM STOPPING]" in r for r in results)
    assert any(p.kind == "system" and "stopped before it finished" in p.content for p in out.posts)


def test_a_coordinator_that_ignores_the_end_is_stopped_after_the_grace_calls():
    block, _, results, _ = _team(_charter(), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}]),
        _dispatch("d2", [{"member": "writer", "brief": "a"}]),
        _dispatch("d3", [{"member": "writer", "brief": "a"}]),
        _dispatch("d4", [{"member": "writer", "brief": "a"}]),
        _response("unreachable"),
    ], _echo, end_grace_calls=2)
    block.request_end("The user ended the team.")

    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "ended_early"
    assert not out.synthesized and out.result == ""
    assert "coordinator was stopped" in out.stop_reason
    assert out.member_runs == 0


def test_a_coordinator_that_never_answers_is_stopped_after_the_grace_time():
    async def hang():
        await asyncio.sleep(60)

    block, *_ = _team(_charter(), [hang], _echo, end_grace_seconds=0.1)

    async def run_and_end():
        task = asyncio.ensure_future(block.run(TeamInput()))
        await asyncio.sleep(0.05)
        block.request_end("ended")
        return await asyncio.wait_for(task, 5)

    out = asyncio.run(run_and_end())

    assert out.outcome == "ended_early" and not out.synthesized
    assert "did not finish within" in out.stop_reason


def test_the_round_limit_refuses_another_dispatch_and_reports_the_limit():
    block, _, results, _ = _team(_charter(max_rounds=1), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}]),
        _dispatch("d2", [{"member": "reviewer", "brief": "b"}]),
        _finish("f1", "What we have.", consensus=False),
    ], _echo)

    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "limit_reached" and out.rounds == 1 and out.synthesized
    assert "Call finish now" in results[0]
    assert "[TEAM STOPPING]" in results[1]


def test_finishing_on_the_last_round_is_a_normal_finish():
    block, *_ = _team(_charter(max_rounds=1), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}]),
        _finish("f1", "Done.", consensus=True),
    ], _echo)

    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "finished" and out.consensus_reached


def test_an_invalid_dispatch_is_a_tool_error_and_spends_no_round():
    block, prompts, results, _ = _team(_charter(), [
        _dispatch("d1", [{"member": "ghost", "brief": "a"}]),
        _dispatch("d2", [{"member": "writer", "brief": "a"}], view="sideways"),
        _finish("f1", "nothing"),
    ], _echo)

    out = asyncio.run(block.run(TeamInput()))

    assert out.rounds == 0 and prompts == []
    assert "Unknown member id(s) ['ghost']" in results[0]
    assert "Unknown board view" in results[1]


def test_a_coordinator_that_stops_without_finish_is_reported_as_such():
    block, *_ = _team(_charter(), [_response("I am done talking.")], _echo)

    out = asyncio.run(block.run(TeamInput()))

    assert out.outcome == "no_finish" and not out.synthesized and not out.consensus_reached
    assert out.result == "I am done talking."


def test_a_failing_member_is_posted_and_reported():
    async def fails(member, prompt):
        raise RuntimeError("provider down")

    block, _, results, _ = _team(_charter(), [
        _dispatch("d1", [{"member": "writer", "brief": "a"}]),
        _finish("f1", "x"),
    ], fails)

    out = asyncio.run(block.run(TeamInput()))

    assert "[writer failed] provider down" in results[0]
    assert out.member_failures == ["`writer` failed: provider down"]


@pytest.mark.parametrize("kwargs, message", [
    (dict(members=[TeamMember(id="a", role="A"), TeamMember(id="a", role="B")]), "unique"),
    (dict(members=[TeamMember(id="coord", role="A")]), "also a member id"),
    (dict(members=[]), "at least one member"),
    (dict(members=[TeamMember(id="a", role="A")], max_rounds=0), "max_rounds"),
])
def test_an_invalid_topology_is_refused(kwargs, message):
    with pytest.raises(ValidationError, match=message):
        TeamCharter(goal="g", consensus="c", coordinator=TeamMember(id="coord", role="C"), **kwargs)


@pytest.mark.parametrize("bad_id", ["Upper", "", "system", "has space", "x" * 33])
def test_an_invalid_member_id_is_refused(bad_id):
    with pytest.raises(ValidationError):
        TeamMember(id=bad_id, role="r")


def test_board_views():
    board = Board()
    board.post("system", "start", kind="system")
    board.post("a", "a1")
    board.post("b", "b1")
    board.post("a", "a2")

    assert [p.id for p in board.select("all")] == [1, 2, 3, 4]
    assert board.select("none") == []
    assert [p.content for p in board.select("latest")] == ["b1", "a2"]
    assert [p.id for p in board.select("last:2")] == [3, 4]
    assert [p.id for p in board.select("ids:4, 2")] == [2, 4]
    assert [p.content for p in board.select("author:a")] == ["a1", "a2"]
    with pytest.raises(ValueError, match="no post"):
        board.select("ids:9")
    with pytest.raises(ValueError, match="Unknown board view"):
        board.select("everything")
    rendered = Board.render(board.select("ids:2"), roles={"a": "Writer"}, max_chars=1)
    assert "a (Writer)" in rendered and "truncated at 1 of 2 characters" in rendered
