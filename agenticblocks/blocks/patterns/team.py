"""Coordinated agent teams: a coordinator dispatches members over a shared board.

A *team* is a topology of agents assembled for one problem. One agent, the
**coordinator**, keeps its whole conversation for the life of the team and
decides who works next. The **members** do the work. Each member starts every
assignment with a fresh context and knows only what the coordinator gives it: its
persona, the team's goal and consensus rule, the coordinator's brief and an
excerpt of the **board**. The board is the team's shared, append-only record:
every contribution is posted there under its author's id, so members talk to
each other through it.

How the team works is left to the coordinator and to the consensus rule, which
is free text. A brainstorm can dispatch every member at once and then ask them
to critique each other; a review loop can alternate a writer and a reviewer
until the reviewer finds nothing critical. The block enforces only what text
cannot: the limits (rounds, member runs), the order and concurrency of member
runs, and how the team ends.

A team ends in one of four ways, reported as ``TeamResult.outcome``:

- ``finished``: the coordinator called ``finish``.
- ``limit_reached``: the limits were spent and the coordinator was told to finish.
- ``ended_early``: the host called :meth:`CoordinatedTeamBlock.request_end` (a
  user ending the team to use its partial result). Running members are stopped
  and the coordinator is asked to deliver the best result the board supports.
- ``no_finish``: the coordinator stopped without calling ``finish``.

After an end is requested or the limits are spent, the coordinator may only
``finish``; other calls are refused, and once ``end_grace_calls`` refusals or
``end_grace_seconds`` have passed the coordinator is cancelled. ``synthesized``
says whether the coordinator wrote the result; when it did not, ``result`` is
its last text (possibly empty) and the board is the partial result. The block
never presents a result as a consensus the coordinator did not declare.

The host supplies the agents. ``coordinator_factory(system_prompt, tools)`` and
``member_factory(member, system_prompt, tools)`` return blocks with
``run(AgentInput) -> AgentOutput`` -- usually ``LLMAgentBlock`` -- built with the
host's models and tools; the block passes in the prompts and the team tools,
which the returned agent must carry.
"""
from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any, Callable, List, Optional

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from agenticblocks.blocks.llm.agent import AgentInput, AgentOutput
from agenticblocks.core.block import Block
from agenticblocks.core.function_block import as_tool

OUTCOME_FINISHED = "finished"
OUTCOME_LIMIT_REACHED = "limit_reached"
OUTCOME_ENDED_EARLY = "ended_early"
OUTCOME_NO_FINISH = "no_finish"
TEAM_OUTCOMES = (OUTCOME_FINISHED, OUTCOME_LIMIT_REACHED, OUTCOME_ENDED_EARLY, OUTCOME_NO_FINISH)

POST_CONTRIBUTION = "contribution"
POST_NOTE = "note"
POST_SYSTEM = "system"

SYSTEM_AUTHOR = "system"
FINISH_TOOL = "finish"

_MEMBER_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_VIEW_IDS = re.compile(r"^ids:\s*(\d+(\s*,\s*\d+)*)$")
_VIEW_LAST = re.compile(r"^last:\s*(\d+)$")
_VIEW_AUTHOR = re.compile(r"^author:\s*([a-z0-9][a-z0-9_-]{0,31})$")

BOARD_VIEW_HELP = (
    "'all' (every post), 'none', 'latest' (the most recent post of each author), "
    "'last:N' (the N most recent posts), 'ids:1,4,7' (those posts), "
    "'author:<id>' (every post of one member)"
)


# ---------------------------------------------------------------------------
# The board
# ---------------------------------------------------------------------------

class BoardPost(BaseModel):
    """One entry of the board. Posts are never edited or removed."""
    id: int
    author: str
    kind: str = POST_CONTRIBUTION
    content: str
    round: int = 0
    created_at: float = Field(default_factory=time.time)


class Board:
    """The team's shared, append-only record, safe to post to from any thread.

    ``on_post`` is called with each new post, synchronously, after it is stored;
    an exception from it propagates to the poster.
    """

    def __init__(self, on_post: Optional[Callable[[BoardPost], Any]] = None):
        self._posts: List[BoardPost] = []
        self._lock = threading.Lock()
        self._on_post = on_post

    def post(self, author: str, content: str, kind: str = POST_CONTRIBUTION, round: int = 0) -> BoardPost:
        with self._lock:
            entry = BoardPost(id=len(self._posts) + 1, author=author, kind=kind,
                              content=str(content or ""), round=round)
            self._posts.append(entry)
        if self._on_post is not None:
            self._on_post(entry)
        return entry

    def posts(self) -> List[BoardPost]:
        with self._lock:
            return list(self._posts)

    def select(self, view: str = "all") -> List[BoardPost]:
        """The posts a *view* names (see ``BOARD_VIEW_HELP``); raises ``ValueError``."""
        posts = self.posts()
        text = str(view or "all").strip().lower()
        if text == "all":
            return posts
        if text == "none":
            return []
        if text == "latest":
            latest: dict[str, BoardPost] = {}
            for entry in posts:
                if entry.kind != POST_SYSTEM:
                    latest[entry.author] = entry
            return sorted(latest.values(), key=lambda p: p.id)
        match = _VIEW_LAST.match(text)
        if match:
            count = int(match.group(1))
            return posts[-count:] if count else []
        match = _VIEW_IDS.match(text)
        if match:
            wanted = [int(x) for x in match.group(1).split(",")]
            known = {p.id: p for p in posts}
            missing = [i for i in wanted if i not in known]
            if missing:
                raise ValueError(f"The board has no post(s) {missing}; it holds posts 1-{len(posts)}.")
            return [known[i] for i in sorted(set(wanted))]
        match = _VIEW_AUTHOR.match(text)
        if match:
            return [p for p in posts if p.author == match.group(1)]
        raise ValueError(f"Unknown board view {view!r}. Use one of: {BOARD_VIEW_HELP}.")

    @staticmethod
    def render(posts: List[BoardPost], roles: Optional[dict] = None, max_chars: Optional[int] = None) -> str:
        """Posts as text, one block per post; *max_chars* truncates each post visibly."""
        if not posts:
            return "(no posts)"
        blocks = []
        for entry in posts:
            who = entry.author
            if roles and entry.author in roles:
                who = f"{entry.author} ({roles[entry.author]})"
            body = entry.content
            if max_chars is not None and len(body) > max_chars:
                body = (body[:max_chars] + f"\n[... post #{entry.id} truncated at {max_chars} of "
                        f"{len(entry.content)} characters; read_board('ids:{entry.id}') shows all of it]")
            tag = "" if entry.kind == POST_CONTRIBUTION else f" [{entry.kind}]"
            blocks.append(f"--- post #{entry.id} · round {entry.round} · {who}{tag} ---\n{body}")
        return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------

class TeamMember(BaseModel):
    """One agent of the team: its id on the board, its role and its persona."""
    id: str
    role: str
    persona: str = ""
    concurrent: bool = True
    """Whether this member may run at the same time as other members of a
    dispatch. A host sets it False for a member whose tools must not run
    concurrently (for example, tools that ask the user something)."""
    metadata: dict = Field(default_factory=dict)
    """Host-owned data (its toolset, its model); the block never reads it."""

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        value = str(value or "").strip()
        if not _MEMBER_ID.match(value) or value == SYSTEM_AUTHOR:
            raise ValueError(
                f"Invalid member id {value!r}: use 1-32 lowercase letters, digits, '-' or '_', "
                f"starting with a letter or digit, and not '{SYSTEM_AUTHOR}'."
            )
        return value

    @field_validator("role")
    @classmethod
    def _valid_role(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("A team member needs a role.")
        return value


class TeamCharter(BaseModel):
    """What the team is for, who is in it and the limits it runs under."""
    goal: str
    consensus: str
    """How the team decides it is done: free text, read by every agent."""
    coordinator: TeamMember
    members: List[TeamMember]
    max_rounds: int = 6
    """Maximum ``dispatch`` calls."""
    max_member_runs: int = 24
    """Maximum member runs over all rounds."""

    @field_validator("goal", "consensus")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("The team needs a goal and a consensus rule.")
        return value

    @model_validator(mode="after")
    def _valid_topology(self) -> "TeamCharter":
        if not self.members:
            raise ValueError("A team needs at least one member besides the coordinator.")
        ids = [m.id for m in self.members]
        if len(set(ids)) != len(ids):
            raise ValueError(f"Member ids must be unique; got {ids}.")
        if self.coordinator.id in ids:
            raise ValueError(f"The coordinator id {self.coordinator.id!r} is also a member id.")
        if not 1 <= self.max_rounds <= 100:
            raise ValueError("max_rounds must be between 1 and 100.")
        if not 1 <= self.max_member_runs <= 500:
            raise ValueError("max_member_runs must be between 1 and 500.")
        return self

    def member(self, member_id: str) -> Optional[TeamMember]:
        return next((m for m in self.members if m.id == member_id), None)

    def roles(self) -> dict:
        roles = {m.id: m.role for m in self.members}
        roles[self.coordinator.id] = self.coordinator.role
        return roles


class Assignment(BaseModel):
    """One member's part of a dispatch."""
    member: str
    """The member id."""
    brief: str
    """What this member is to do now, with everything it needs: it sees nothing else."""


class TeamInput(BaseModel):
    task: str = ""
    """Extra instructions for the coordinator, beyond the charter."""


class TeamResult(BaseModel):
    outcome: str
    consensus_reached: bool = False
    """What the coordinator declared in ``finish``; False when it did not finish."""
    synthesized: bool = False
    """True when the coordinator wrote ``result`` with ``finish``."""
    result: str = ""
    stop_reason: str = ""
    rounds: int = 0
    member_runs: int = 0
    posts: List[BoardPost] = Field(default_factory=list)
    member_failures: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def _member_lines(charter: TeamCharter) -> str:
    lines = []
    for m in charter.members:
        persona = " ".join(m.persona.split())
        if len(persona) > 300:
            persona = persona[:300] + "..."
        lines.append(f"- `{m.id}` — {m.role}" + (f": {persona}" if persona else ""))
    return "\n".join(lines)


def coordinator_system_prompt(charter: TeamCharter, end_grace_calls: int) -> str:
    c = charter.coordinator
    return (
        f"You are `{c.id}`, the coordinator of a team of agents. Your role: {c.role}.\n"
        + (f"Your persona: {c.persona}\n" if c.persona else "")
        + "\n## The team's goal\n"
        f"{charter.goal}\n\n"
        "## How the team decides it is done (consensus rule)\n"
        f"{charter.consensus}\n\n"
        "## Members\n"
        f"{_member_lines(charter)}\n\n"
        "## How you work\n"
        "- `dispatch(assignments, board_view)` runs members. Each assignment names a member and its "
        "brief. A member starts every assignment with a fresh context: it knows its persona, the goal, "
        "the consensus rule, your brief and the board excerpt `board_view` selects -- nothing else. Put "
        "in the brief everything it needs for this step. Members that can run together do; otherwise "
        "they run in the order you list them, and a later one sees what an earlier one posted.\n"
        f"- Board views: {BOARD_VIEW_HELP}.\n"
        "- Every member's answer is posted to the shared board under its id, and `dispatch` returns "
        "those posts to you. `post(content)` adds a note of yours (a synthesis, a decision); "
        "`read_board(view)` reads posts again.\n"
        "- You keep your whole conversation; the members do not. You decide who works next, and when "
        "the consensus rule is met.\n"
        f"- Limits: at most {charter.max_rounds} dispatch calls and {charter.max_member_runs} member "
        "runs in total. Every dispatch result says how many remain.\n"
        "- When the consensus rule is met, call `finish(result, consensus_reached=true)` with the "
        "team's final result written in full: it is the only thing that leaves the team. If the team "
        "cannot reach it, call `finish` with the best result and `consensus_reached=false`, saying why.\n"
        "- If you are told the team was ended or its limits are spent, call `finish` at once with the "
        "best result the board supports, and say plainly what is incomplete. Any other call is refused, "
        f"and after {end_grace_calls} refused calls the team stops without your result.\n"
        "- Report only what members posted; never present an idea or a check no member made as done.\n"
    )


def member_system_prompt(charter: TeamCharter, member: TeamMember) -> str:
    return (
        f"You are `{member.id}`, a member of a team of agents. Your role: {member.role}.\n"
        + (f"Your persona: {member.persona}\n" if member.persona else "")
        + "\n## The team's goal\n"
        f"{charter.goal}\n\n"
        "## How the team decides it is done (consensus rule)\n"
        f"{charter.consensus}\n\n"
        f"The coordinator, `{charter.coordinator.id}` ({charter.coordinator.role}), assigns the work. "
        "You start this assignment with a fresh context: the brief and the board excerpt below are "
        "what you know. `read_board(view)` reads other posts of the shared board "
        f"({BOARD_VIEW_HELP}).\n"
        "Your final answer is posted to the board under your id, for the coordinator and the other "
        "members: write it as your contribution to the team, complete and self-contained. Say plainly "
        "what you could not do and why.\n"
    )


def member_prompt(member: TeamMember, brief: str, board_excerpt: str, round_no: int) -> str:
    return (
        f"ROUND {round_no} — ASSIGNMENT FOR `{member.id}`\n\n"
        f"## Brief from the coordinator\n{brief}\n\n"
        f"## Board excerpt\n{board_excerpt}\n"
    )


def _failed_calls(output: Any) -> List[str]:
    records = getattr(output, "tool_calls", None) or []
    return [f"{r.tool}: {r.error}" for r in records if not getattr(r, "ok", True)]


# ---------------------------------------------------------------------------
# The block
# ---------------------------------------------------------------------------

class CoordinatedTeamBlock(Block[TeamInput, TeamResult]):
    name: str = "team"
    description: str = "A coordinator agent that dispatches team members over a shared board."
    charter: TeamCharter
    coordinator_factory: Callable[[str, List[Block]], Any]
    """``(system_prompt, tools) -> agent``; the agent must carry *tools*."""
    member_factory: Callable[[TeamMember, str, List[Block]], Any]
    """``(member, system_prompt, tools) -> agent``; a fresh agent per assignment."""
    on_post: Optional[Callable[[BoardPost], Any]] = None
    on_round: Optional[Callable[[int, List[str]], Any]] = None
    """Called with the round number and the member ids before a dispatch runs."""
    on_member_end: Optional[Callable[[TeamMember, Optional[Any], Optional[BaseException]], Any]] = None
    """Called when a member run ends: its output, or the exception (a
    ``CancelledError`` when the team ended while it ran)."""
    max_post_chars: int = 6000
    """Characters of each post a dispatch result shows the coordinator."""
    end_grace_calls: int = 2
    end_grace_seconds: float = 300.0

    model_config = {"arbitrary_types_allowed": True}

    _board: Optional[Board] = PrivateAttr(default=None)
    _loop: Optional[asyncio.AbstractEventLoop] = PrivateAttr(default=None)
    _end_event: Optional[asyncio.Event] = PrivateAttr(default=None)
    _end_requested: bool = PrivateAttr(default=False)
    _end_reason: str = PrivateAttr(default="")
    _lock: Any = PrivateAttr(default_factory=threading.Lock)

    # -- control from the host ------------------------------------------------

    def request_end(self, reason: str = "The user ended the team.") -> bool:
        """Ask the team to stop and deliver its partial result. Safe from any thread.

        Returns False when the team already had an end requested.
        """
        with self._lock:
            if self._end_requested:
                return False
            self._end_requested = True
            self._end_reason = str(reason or "The team was ended.")
            loop, event = self._loop, self._end_event
        if loop is not None and event is not None:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:  # the loop already closed: the run is over
                pass
        return True

    @property
    def end_requested(self) -> bool:
        return self._end_requested

    @property
    def board(self) -> Optional[Board]:
        return self._board

    # -- the run --------------------------------------------------------------

    async def run(self, input: TeamInput) -> TeamResult:
        charter = self.charter
        roles = charter.roles()
        board = Board(on_post=self.on_post)
        self._board = board
        loop = asyncio.get_running_loop()
        end_event = asyncio.Event()
        with self._lock:
            self._loop, self._end_event = loop, end_event
            if self._end_requested:
                end_event.set()
        state = {
            "rounds": 0,
            "runs": 0,
            "limit": "",           # why the limits ended the team, once they did
            "refused": 0,          # calls refused after the end
            "limit_hit": False,    # the coordinator tried to go on past the limits
            "aborted": "",         # why the coordinator was cancelled, once it was
            "coord_task": None,
            "finished": None,      # (result, consensus_reached) once finish was called
            "failures": [],
        }

        board.post(SYSTEM_AUTHOR, f"Team started.\nGoal: {charter.goal}\nConsensus rule: {charter.consensus}",
                   kind=POST_SYSTEM)

        def stopping() -> str:
            """Why only `finish` is allowed now, or "" while the team works."""
            if end_event.is_set():
                return self._end_reason or "The team was ended."
            return state["limit"]

        def spend_grace() -> None:
            state["refused"] += 1
            if state["refused"] > self.end_grace_calls and not state["aborted"]:
                state["aborted"] = (f"the coordinator made more than {self.end_grace_calls} calls other "
                                    "than finish after the team was told to stop")
                # Called from inside the coordinator's own tool call: the
                # cancellation lands at its next await, before another request.
                if state["coord_task"] is not None:
                    state["coord_task"].cancel()

        def refuse(why: str) -> str:
            if not end_event.is_set():
                state["limit_hit"] = True
            spend_grace()
            return (
                f"[TEAM STOPPING] {why} Only `finish` is accepted now. Call finish(result, "
                "consensus_reached) at once with the best result the board supports, and say plainly "
                "what is incomplete."
            )

        def remaining() -> str:
            return (f"Rounds used: {state['rounds']}/{charter.max_rounds}. "
                    f"Member runs used: {state['runs']}/{charter.max_member_runs}.")

        async def run_member(member: TeamMember, brief: str, view: str, round_no: int) -> str:
            excerpt = Board.render(board.select(view), roles=roles, max_chars=self.max_post_chars)
            agent = self.member_factory(member, member_system_prompt(charter, member), [read_board_tool])
            output = None
            try:
                output = await agent.run(AgentInput(prompt=member_prompt(member, brief, excerpt, round_no)))
            except asyncio.CancelledError as exc:
                board.post(SYSTEM_AUTHOR, f"`{member.id}` was stopped before it finished.",
                           kind=POST_SYSTEM, round=round_no)
                if self.on_member_end is not None:
                    self.on_member_end(member, None, exc)
                raise
            except Exception as exc:
                message = f"`{member.id}` failed: {exc}"
                state["failures"].append(message)
                board.post(SYSTEM_AUTHOR, message, kind=POST_SYSTEM, round=round_no)
                if self.on_member_end is not None:
                    self.on_member_end(member, None, exc)
                return f"[{member.id} failed] {exc}"
            text = str(getattr(output, "response", "") or "").strip() or "(The member returned no contribution.)"
            entry = board.post(member.id, text, kind=POST_CONTRIBUTION, round=round_no)
            failed = _failed_calls(output)
            if failed:
                state["failures"].extend(f"{member.id} — {f}" for f in failed)
            if self.on_member_end is not None:
                self.on_member_end(member, output, None)
            notes = ""
            if failed:
                shown = failed[:8]
                notes = "\n(Tool calls of this member that failed: " + "; ".join(shown)
                notes += f"; and {len(failed) - len(shown)} more)" if len(failed) > len(shown) else ")"
            return Board.render([entry], roles=roles, max_chars=self.max_post_chars) + notes

        async def until_end(tasks: List[asyncio.Task]) -> bool:
            """Wait for *tasks*; True when the team was ended first (they are then cancelled)."""
            end_wait = asyncio.ensure_future(end_event.wait())

            async def stop_all() -> None:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

            try:
                pending = set(tasks)
                while pending:
                    done, pending = await asyncio.wait(pending | {end_wait}, return_when=asyncio.FIRST_COMPLETED)
                    if end_wait in done:
                        await stop_all()
                        return True
                    pending.discard(end_wait)
                return False
            except asyncio.CancelledError:
                # The whole team is being cancelled (the host's turn stopped):
                # asyncio.wait does not cancel what it waits on, so the members
                # would keep running with nobody to report to.
                await stop_all()
                raise
            finally:
                end_wait.cancel()

        @as_tool(
            name="dispatch",
            description=(
                "Run team members on assignments. Each assignment names a member id and its brief "
                "(everything that member needs: it sees nothing but its persona, the goal, the "
                f"consensus rule, the brief and the board excerpt). board_view selects that excerpt: {BOARD_VIEW_HELP}. "
                "Returns every member's post."
            ),
        )
        async def dispatch(assignments: List[Assignment], board_view: str = "all") -> str:
            why = stopping()
            if why:
                return refuse(why)
            items = [a if isinstance(a, Assignment) else Assignment(**a) for a in assignments]
            if not items:
                raise ValueError("dispatch needs at least one assignment.")
            ids = [a.member for a in items]
            unknown = [i for i in ids if charter.member(i) is None]
            if unknown:
                raise ValueError(f"Unknown member id(s) {unknown}. Members: {[m.id for m in charter.members]}.")
            if len(set(ids)) != len(ids):
                raise ValueError(f"A member appears twice in one dispatch: {ids}. Dispatch it again later.")
            board.select(board_view)  # an invalid view fails before anything runs
            if state["rounds"] >= charter.max_rounds:
                state["limit"] = f"All {charter.max_rounds} rounds are used."
                return refuse(state["limit"])
            left = charter.max_member_runs - state["runs"]
            if left <= 0:
                state["limit"] = f"All {charter.max_member_runs} member runs are used."
                return refuse(state["limit"])
            if len(items) > left:
                return (f"Not run: only {left} member run(s) remain and this dispatch asks for {len(items)}. "
                        "Dispatch at most that many members. " + remaining())

            state["rounds"] += 1
            state["runs"] += len(items)
            round_no = state["rounds"]
            if self.on_round is not None:
                self.on_round(round_no, ids)

            members = [charter.member(a.member) for a in items]
            together = len(items) > 1 and all(m.concurrent for m in members)
            results: List[str] = []
            ended = False
            if together:
                tasks = [asyncio.ensure_future(run_member(m, a.brief, board_view, round_no))
                         for m, a in zip(members, items)]
                ended = await until_end(tasks)
                if not ended:
                    results = [t.result() for t in tasks]
            else:
                for m, a in zip(members, items):
                    task = asyncio.ensure_future(run_member(m, a.brief, board_view, round_no))
                    if await until_end([task]):
                        ended = True
                        break
                    results.append(task.result())
            if ended:
                done = "\n\n".join(results)
                return refuse(
                    (self._end_reason or "The team was ended.")
                    + " Members still running were stopped; their work is lost."
                    + (f"\nPosts completed in this dispatch:\n{done}" if done else "")
                )
            if state["rounds"] >= charter.max_rounds or state["runs"] >= charter.max_member_runs:
                state["limit"] = "The team's limits are now spent."
                return "\n\n".join(results) + f"\n\n{remaining()} {state['limit']} Call finish now."
            return "\n\n".join(results) + f"\n\n{remaining()}"

        @as_tool(name="post", description="Add a note of yours (a synthesis, a decision) to the shared board.")
        def post(content: str) -> str:
            why = stopping()
            if why:
                return refuse(why)
            entry = board.post(charter.coordinator.id, content, kind=POST_NOTE, round=state["rounds"])
            return f"Posted as #{entry.id}."

        @as_tool(name="read_board", description=f"Read posts of the shared board. view: {BOARD_VIEW_HELP}.")
        def read_board_coordinator(view: str = "all") -> str:
            if stopping():
                spend_grace()
            return Board.render(board.select(view), roles=roles)

        @as_tool(name="read_board", description=f"Read posts of the shared board. view: {BOARD_VIEW_HELP}.")
        def read_board_tool(view: str = "all") -> str:
            return Board.render(board.select(view), roles=roles, max_chars=self.max_post_chars)

        @as_tool(
            name=FINISH_TOOL,
            description=(
                "End the team with its final result, written in full. consensus_reached says whether "
                "the consensus rule was met."
            ),
        )
        def finish(result: str, consensus_reached: bool) -> str:
            state["finished"] = (str(result or ""), bool(consensus_reached))
            board.post(charter.coordinator.id, str(result or ""), kind=POST_NOTE, round=state["rounds"])
            return "The team's result was recorded."

        coordinator = self.coordinator_factory(
            coordinator_system_prompt(charter, self.end_grace_calls),
            [dispatch, post, read_board_coordinator, finish],
        )
        terminations = getattr(coordinator, "termination_tools", None)
        if isinstance(terminations, list) and FINISH_TOOL not in terminations:
            coordinator.termination_tools = [*terminations, FINISH_TOOL]

        prompt = (
            "Coordinate the team to reach its goal under the consensus rule."
            + (f"\n\n## Instructions\n{input.task}" if str(input.task or "").strip() else "")
        )
        coord_task = asyncio.ensure_future(coordinator.run(AgentInput(prompt=prompt)))
        state["coord_task"] = coord_task
        end_wait = asyncio.ensure_future(end_event.wait())
        output: Optional[AgentOutput] = None
        try:
            pending = {coord_task, end_wait}
            deadline = None
            while True:
                timeout = None if deadline is None else max(0.0, deadline - loop.time())
                done, pending = await asyncio.wait(pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if coord_task in done:
                    break
                if end_wait in done:
                    deadline = loop.time() + self.end_grace_seconds
                    continue
                if not done:  # the grace time after the end request ran out
                    state["aborted"] = (f"the coordinator did not finish within "
                                        f"{self.end_grace_seconds:.0f} s of the end request")
                    coord_task.cancel()
                    await asyncio.gather(coord_task, return_exceptions=True)
                    break
            if coord_task.cancelled():
                if not state["aborted"]:
                    raise asyncio.CancelledError()
            else:
                output = coord_task.result()  # an exception from the coordinator propagates
        finally:
            end_wait.cancel()
            if not coord_task.done():
                coord_task.cancel()
                await asyncio.gather(coord_task, return_exceptions=True)
        aborted = state["aborted"]

        finished = state["finished"]
        if end_event.is_set():
            outcome = OUTCOME_ENDED_EARLY
            stop_reason = self._end_reason or "The team was ended."
        elif state["limit_hit"] or (state["limit"] and finished is None):
            # A coordinator that spent the last round and then finished was not
            # stopped by the limits; one that tried to go on past them was.
            outcome = OUTCOME_LIMIT_REACHED
            stop_reason = state["limit"]
        elif finished is not None:
            outcome = OUTCOME_FINISHED
            stop_reason = "The coordinator called finish."
        else:
            outcome = OUTCOME_NO_FINISH
            stop_reason = "The coordinator stopped without calling finish."
        if aborted:
            stop_reason += f" The coordinator was stopped: {aborted}."

        if finished is not None:
            result_text, consensus = finished
            synthesized = True
        else:
            result_text = str(getattr(output, "final_text", "") or getattr(output, "response", "") or "") if output else ""
            consensus = False
            synthesized = False

        board.post(SYSTEM_AUTHOR, f"Team ended ({outcome}). {stop_reason}", kind=POST_SYSTEM, round=state["rounds"])
        return TeamResult(
            outcome=outcome,
            consensus_reached=consensus,
            synthesized=synthesized,
            result=result_text,
            stop_reason=stop_reason,
            rounds=state["rounds"],
            member_runs=state["runs"],
            posts=board.posts(),
            member_failures=list(state["failures"]),
        )
