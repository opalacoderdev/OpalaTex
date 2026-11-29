// State of the live agent panel and of the teams of the current turn
// (PROJECT_DESIGN 2.35).
//
// The backend publishes every change of an agent as an `agent_activity` event
// (`opalatex/agent_activity.py`) and every team milestone as `team_*` events
// (`opalatex/teams.py`). These are the pure reducers that turn them into what
// the panel shows, kept apart from React so they can be tested with node:test.
//
// The backend sends codes, never sentences: `status` is a fixed value and
// `step.code` is the tool name. `describeAgentStep` words them through i18n.

export const TERMINAL_STATUSES = new Set(['done', 'failed', 'cancelled']);

export const createAgentActivity = () => ({ agents: {}, order: [] });

export function applyAgentActivity(state, payload) {
  const current = state || createAgentActivity();
  const op = payload?.op;
  if (op === 'reset') return createAgentActivity();
  if (op === 'upsert') {
    const agent = payload.agent_state;
    if (!agent || !agent.id) return current;
    const known = Object.prototype.hasOwnProperty.call(current.agents, agent.id);
    return {
      agents: { ...current.agents, [agent.id]: agent },
      order: known ? current.order : [...current.order, agent.id],
    };
  }
  return current;
}

/** The state a reconnecting window rebuilds from `GET /api/agents/activity`. */
export function agentActivityFromSnapshot(agents) {
  let state = createAgentActivity();
  for (const agent of Array.isArray(agents) ? agents : []) {
    state = applyAgentActivity(state, { op: 'upsert', agent_state: agent });
  }
  return state;
}

export function listAgents(state) {
  if (!state) return [];
  return state.order.map(id => state.agents[id]).filter(Boolean);
}

/** Counts for the header badge: running agents by kind, and how many ended. */
export function agentCounts(state) {
  const byKind = {};
  let active = 0;
  let ended = 0;
  for (const agent of listAgents(state)) {
    if (TERMINAL_STATUSES.has(agent.status)) {
      ended += 1;
    } else {
      active += 1;
      byKind[agent.kind] = (byKind[agent.kind] || 0) + 1;
    }
  }
  return { active, ended, total: active + ended, byKind };
}

/** True when the panel has something besides the main agent to show. */
export function hasAuxiliaryAgents(state, teams) {
  if (teams && Object.keys(teams).length) return true;
  return listAgents(state).some(agent => agent.kind !== 'main');
}

/**
 * Rows for the panel, in the order agents started: main agent, then helpers
 * and subagents, then one group per team (coordinator first, then members).
 */
export function groupAgents(state, teams = {}) {
  const agents = listAgents(state);
  const rows = [];
  const teamGroups = {};
  for (const agent of agents) {
    if (agent.team_id) {
      const group = teamGroups[agent.team_id] || (teamGroups[agent.team_id] = { coordinator: null, members: [] });
      if (agent.kind === 'team_coordinator') group.coordinator = agent;
      else group.members.push(agent);
    } else {
      rows.push({ type: 'agent', agent });
    }
  }
  const teamIds = [...new Set([...Object.keys(teams || {}), ...Object.keys(teamGroups)])];
  for (const teamId of teamIds) {
    const group = teamGroups[teamId] || { coordinator: null, members: [] };
    rows.push({ type: 'team', teamId, team: teams?.[teamId] || null, ...group });
  }
  return rows;
}

// ── Teams ───────────────────────────────────────────────────────────────────

export const createTeams = () => ({});

export function applyTeamEvent(teams, event, data) {
  const current = teams || createTeams();
  const teamId = data?.team_id;
  if (!teamId) return current;
  const team = current[teamId];
  switch (event) {
    case 'team_started':
      return {
        ...current,
        [teamId]: {
          teamId,
          title: data.title || '',
          goal: data.goal || '',
          consensus: data.consensus || '',
          model: data.model || '',
          agents: Array.isArray(data.agents) ? data.agents : [],
          maxRounds: data.max_rounds || 0,
          maxMemberRuns: data.max_member_runs || 0,
          path: data.path || '',
          round: 0,
          posts: team?.posts || [],
          status: 'running',
          outcome: '',
        },
      };
    case 'team_round':
      if (!team) return current;
      return { ...current, [teamId]: { ...team, round: data.round || team.round } };
    case 'team_post': {
      const post = data.post;
      if (!post || post.id === undefined) return current;
      const base = team || { teamId, title: '', posts: [], status: 'running', round: 0, agents: [] };
      if (base.posts.some(p => p.id === post.id)) return current;
      return { ...current, [teamId]: { ...base, posts: [...base.posts, post] } };
    }
    case 'team_finished':
      if (!team) return current;
      return {
        ...current,
        [teamId]: {
          ...team,
          status: 'finished',
          outcome: data.outcome || '',
          consensusReached: !!data.consensus_reached,
          synthesized: !!data.synthesized,
        },
      };
    case 'team_end_requested':
      if (!team || team.status !== 'running') return current;
      return { ...current, [teamId]: { ...team, status: 'ending' } };
    default:
      return current;
  }
}

/** Teams a reconnecting window rebuilds from `GET /api/agents/activity`. */
export function teamsFromSnapshot(list) {
  let teams = createTeams();
  for (const item of Array.isArray(list) ? list : []) {
    teams = applyTeamEvent(teams, 'team_started', { team_id: item.team_id, title: item.title });
    for (const post of item.posts || []) {
      teams = applyTeamEvent(teams, 'team_post', { team_id: item.team_id, post });
    }
    if (item.end_requested) teams = applyTeamEvent(teams, 'team_end_requested', { team_id: item.team_id });
  }
  return teams;
}

/** The role shown for an author on a team's board. */
export function teamRoles(team) {
  const roles = {};
  for (const agent of team?.agents || []) roles[agent.id] = agent.role;
  return roles;
}

// ── Wording ─────────────────────────────────────────────────────────────────

// Tool names grouped by the verb shown for them; anything else is "Using <tool>".
const STEP_VERBS = {
  read_file: 'reading', read_content_pos: 'reading', read_document: 'reading', diff_files: 'comparing',
  search_code: 'searching', find_symbol: 'searching', code_outline: 'outlining',
  get_project_overview: 'overview', inspect_project: 'overview', inspect_git: 'git',
  web_search: 'webSearch', analyze_image: 'image',
  write_file: 'writing', edit_file: 'writing', write_content_pos: 'writing', replace_content_range: 'writing',
  run_command: 'running', run_python_script: 'running', run_background_command: 'running',
  compile_latex: 'compiling', run_skill: 'delegating', run_agent: 'delegating', wait_agents: 'waitingAgents',
  start_team: 'team', dispatch: 'dispatching', read_board: 'readingBoard', post: 'posting', finish: 'finishing',
  ask_question: 'asking',
};

export function describeAgentStep(t, agent) {
  if (!agent) return '';
  const status = agent.status;
  if (status === 'running_tool' && agent.step?.code) {
    const verb = STEP_VERBS[agent.step.code];
    const target = agent.step.target || '';
    const range = agent.step.range ? ` (${agent.step.range})` : '';
    if (verb) {
      return t(`agentPanel.step.${verb}`, { target: `${target}${range}`, tool: agent.step.code })
        .replace(/\s+$/, '').replace(/:\s*$/, '');
    }
    return t('agentPanel.step.using', { tool: agent.step.code, target: `${target}${range}` })
      .replace(/\s+$/, '').replace(/:\s*$/, '');
  }
  return t(`agentPanel.status.${status || 'starting'}`);
}

export function formatElapsed(agent, nowMs) {
  if (!agent?.started_at) return '';
  const end = agent.ended_at ? agent.ended_at * 1000 : nowMs;
  const seconds = Math.max(0, Math.round((end - agent.started_at * 1000) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes < 60 ? `${minutes}m${String(rest).padStart(2, '0')}s` : `${Math.floor(minutes / 60)}h${String(minutes % 60).padStart(2, '0')}m`;
}
