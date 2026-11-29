import test from 'node:test';
import assert from 'node:assert/strict';

import {
  agentActivityFromSnapshot,
  agentCounts,
  applyAgentActivity,
  applyTeamEvent,
  createAgentActivity,
  describeAgentStep,
  formatElapsed,
  groupAgents,
  hasAuxiliaryAgents,
  teamRoles,
  teamsFromSnapshot,
} from '../agentActivity.js';

const agent = (id, kind, status = 'thinking', extra = {}) => ({ id, kind, status, label: id, ...extra });
const upsert = (state, a) => applyAgentActivity(state, { op: 'upsert', agent_state: a });

// A stand-in for i18next's `t`: returns the key and its interpolated values.
const t = (key, opts) => {
  if (!opts || typeof opts !== 'object') return key;
  return `${key}|${Object.entries(opts).map(([k, v]) => `${k}=${v}`).join(',')}`;
};

test('upserts keep the order agents started in, and reset empties the panel', () => {
  let state = createAgentActivity();
  state = upsert(state, agent('main', 'main'));
  state = upsert(state, agent('helper:1', 'helper'));
  state = upsert(state, agent('main', 'main', 'running_tool'));

  assert.deepEqual(state.order, ['main', 'helper:1']);
  assert.equal(state.agents.main.status, 'running_tool');
  assert.deepEqual(applyAgentActivity(state, { op: 'reset' }), createAgentActivity());
});

test('counts running agents by kind and ended agents apart', () => {
  let state = createAgentActivity();
  state = upsert(state, agent('main', 'main'));
  state = upsert(state, agent('team:1/coord', 'team_coordinator', 'waiting', { team_id: '1' }));
  state = upsert(state, agent('team:1/a#1', 'team_member', 'running_tool', { team_id: '1' }));
  state = upsert(state, agent('team:1/b#2', 'team_member', 'done', { team_id: '1' }));

  const counts = agentCounts(state);
  assert.equal(counts.active, 3);
  assert.equal(counts.ended, 1);
  assert.deepEqual(counts.byKind, { main: 1, team_coordinator: 1, team_member: 1 });
});

test('the panel appears only when there is more than the main agent', () => {
  const onlyMain = upsert(createAgentActivity(), agent('main', 'main'));
  assert.equal(hasAuxiliaryAgents(onlyMain, {}), false);
  assert.equal(hasAuxiliaryAgents(upsert(onlyMain, agent('subagent:1', 'subagent')), {}), true);
  assert.equal(hasAuxiliaryAgents(onlyMain, { t1: { teamId: 't1' } }), true);
});

test('team agents are grouped under their team, coordinator first', () => {
  let state = createAgentActivity();
  state = upsert(state, agent('main', 'main'));
  state = upsert(state, agent('team:1/w#1', 'team_member', 'thinking', { team_id: '1' }));
  state = upsert(state, agent('team:1/coord', 'team_coordinator', 'waiting', { team_id: '1' }));
  state = upsert(state, agent('helper:1', 'helper'));

  const rows = groupAgents(state, { 1: { teamId: '1', title: 'Review' } });

  assert.deepEqual(rows.map(r => r.type), ['agent', 'agent', 'team']);
  assert.equal(rows[2].coordinator.id, 'team:1/coord');
  assert.deepEqual(rows[2].members.map(m => m.id), ['team:1/w#1']);
  assert.equal(rows[2].team.title, 'Review');
});

test('team events build the board, ignore a repeated post and record the outcome', () => {
  let teams = applyTeamEvent({}, 'team_started', {
    team_id: 't', title: 'Brainstorm', model: 'm', max_rounds: 4,
    agents: [{ id: 'coord', role: 'Computer scientist' }, { id: 'phil', role: 'Philosopher' }],
  });
  teams = applyTeamEvent(teams, 'team_round', { team_id: 't', round: 2 });
  const post = { id: 2, author: 'phil', kind: 'contribution', content: 'idea', round: 1 };
  teams = applyTeamEvent(teams, 'team_post', { team_id: 't', post });
  teams = applyTeamEvent(teams, 'team_post', { team_id: 't', post });
  teams = applyTeamEvent(teams, 'team_end_requested', { team_id: 't' });
  assert.equal(teams.t.status, 'ending');
  teams = applyTeamEvent(teams, 'team_finished', { team_id: 't', outcome: 'ended_early', synthesized: true });

  assert.equal(teams.t.round, 2);
  assert.equal(teams.t.posts.length, 1);
  assert.equal(teams.t.status, 'finished');
  assert.equal(teams.t.outcome, 'ended_early');
  assert.deepEqual(teamRoles(teams.t), { coord: 'Computer scientist', phil: 'Philosopher' });
});

test('a reconnecting window rebuilds the state from the snapshot', () => {
  const state = agentActivityFromSnapshot([agent('main', 'main'), agent('helper:1', 'helper', 'done')]);
  assert.deepEqual(state.order, ['main', 'helper:1']);
  const teams = teamsFromSnapshot([{ team_id: 't', title: 'X', end_requested: true, posts: [{ id: 1, author: 'system', kind: 'system', content: 'start' }] }]);
  assert.equal(teams.t.posts.length, 1);
  assert.equal(teams.t.status, 'ending');
});

test('a step is worded from the tool and its target, a status from its code', () => {
  assert.equal(
    describeAgentStep(t, agent('a', 'helper', 'running_tool', { step: { code: 'read_file', target: 'main.tex', range: '10–20' } })),
    'agentPanel.step.reading|target=main.tex (10–20),tool=read_file',
  );
  assert.equal(
    describeAgentStep(t, agent('a', 'helper', 'running_tool', { step: { code: 'mystery' } })),
    'agentPanel.step.using|tool=mystery,target=',
  );
  assert.equal(describeAgentStep(t, agent('a', 'helper', 'waiting_provider')), 'agentPanel.status.waiting_provider');
});

test('elapsed time runs until the agent ends', () => {
  const started = agent('a', 'helper', 'thinking', { started_at: 100 });
  assert.equal(formatElapsed(started, 145_000), '45s');
  assert.equal(formatElapsed({ ...started, ended_at: 230 }, 999_000), '2m10s');
});
