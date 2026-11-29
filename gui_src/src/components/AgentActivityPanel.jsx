import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bot, ChevronDown, ChevronRight, LayoutList, Users, Square } from 'lucide-react';

import {
  TERMINAL_STATUSES,
  agentCounts,
  describeAgentStep,
  formatElapsed,
  groupAgents,
  hasAuxiliaryAgents,
} from '../utils/agentActivity.js';

const STATUS_COLORS = {
  done: 'var(--vscode-testing-iconPassed, #73c991)',
  failed: 'var(--vscode-errorForeground, #f48771)',
  cancelled: 'var(--vscode-editorWarning-foreground, #cca700)',
};

function StatusDot({ status }) {
  const running = !TERMINAL_STATUSES.has(status);
  return (
    <span
      aria-hidden="true"
      className={running ? 'spin-slow' : undefined}
      style={{
        width: '7px',
        height: '7px',
        borderRadius: '50%',
        flexShrink: 0,
        background: running ? 'var(--vscode-accent, #3794ff)' : (STATUS_COLORS[status] || 'var(--vscode-text-muted)'),
        opacity: running ? 1 : 0.8,
      }}
    />
  );
}

function AgentRow({ agent, now, indent = 0 }) {
  const { t } = useTranslation();
  const ended = TERMINAL_STATUSES.has(agent.status);
  const label = agent.kind === 'main'
    ? t('agentPanel.kind.main', 'Main agent')
    : (agent.label || agent.id);
  const kind = t(`agentPanel.kind.${agent.kind}`, agent.kind);
  return (
    <div
      className="agent-activity-row"
      style={{
        display: 'grid',
        gridTemplateColumns: '10px minmax(0, 1.1fr) minmax(0, 2fr) auto',
        alignItems: 'center',
        gap: '8px',
        padding: `3px 8px 3px ${8 + indent * 14}px`,
        fontSize: '12px',
        opacity: ended ? 0.6 : 1,
      }}
      title={agent.note || undefined}
    >
      <StatusDot status={agent.status} />
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        <span style={{ fontWeight: 600 }}>{label}</span>
        {agent.kind !== 'main' && (
          <span style={{ color: 'var(--vscode-text-muted)', marginLeft: '6px' }}>{kind}</span>
        )}
      </span>
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--vscode-descriptionForeground)' }}>
        {describeAgentStep(t, agent)}
        {agent.note && !ended && (
          <span style={{ color: 'var(--vscode-text-muted)', marginLeft: '6px' }}>· {agent.note}</span>
        )}
      </span>
      <span style={{ color: 'var(--vscode-text-muted)', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
        {t('agentPanel.toolCount', '{{count}} tools', { count: agent.tool_calls || 0 })}
        {agent.tool_errors ? ` · ${t('agentPanel.toolErrors', '{{count}} failed', { count: agent.tool_errors })}` : ''}
        {' · '}{formatElapsed(agent, now)}
        {agent.model ? ` · ${agent.model}` : ''}
      </span>
    </div>
  );
}

function TeamGroup({ row, now, onEndTeam, onOpenBoard }) {
  const { t } = useTranslation();
  const team = row.team;
  const running = !team || team.status === 'running';
  const ending = team?.status === 'ending';
  const finished = team?.status === 'finished';
  return (
    <div style={{ borderTop: '1px solid var(--vscode-border)', paddingTop: '2px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '4px 8px', fontSize: '12px' }}>
        <Users size={13} aria-hidden="true" />
        <span style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {t('agentPanel.team', 'Team "{{title}}"', { title: team?.title || row.teamId })}
        </span>
        {team?.maxRounds ? (
          <span style={{ color: 'var(--vscode-text-muted)' }}>
            {t('agentPanel.round', 'round {{round}}/{{max}}', { round: team.round || 0, max: team.maxRounds })}
          </span>
        ) : null}
        {ending && <span style={{ color: STATUS_COLORS.cancelled }}>{t('agentPanel.teamEnding', 'ending…')}</span>}
        {finished && (
          <span style={{ color: 'var(--vscode-text-muted)' }}>
            {t(`agentPanel.outcome.${team.outcome}`, team.outcome)}
          </span>
        )}
        <span style={{ flex: 1 }} />
        <button
          type="button"
          className="vscode-button-secondary"
          style={{ fontSize: '11px', padding: '2px 8px', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
          onClick={() => onOpenBoard?.(row.teamId)}
        >
          <LayoutList size={11} aria-hidden="true" />
          {t('agentPanel.openBoard', 'Board')}
          {team?.posts?.length ? ` (${team.posts.length})` : ''}
        </button>
        {running && (
          <button
            type="button"
            className="vscode-button-secondary"
            style={{ fontSize: '11px', padding: '2px 8px', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
            title={t('agentPanel.endTeamHint', 'Stop the team now and give its partial result to the main agent')}
            onClick={() => onEndTeam?.(row.teamId)}
          >
            <Square size={10} aria-hidden="true" />
            {t('agentPanel.endTeam', 'End team, use partial result')}
          </button>
        )}
      </div>
      {row.coordinator && <AgentRow agent={row.coordinator} now={now} indent={1} />}
      {row.members.map(agent => <AgentRow key={agent.id} agent={agent} now={now} indent={2} />)}
    </div>
  );
}

/**
 * Who is working in this turn and what each one is doing (PROJECT_DESIGN 2.35).
 *
 * Shown above the chat input while the turn has agents besides the main one,
 * and until the next turn starts, so a finished team's summary stays readable.
 */
export default function AgentActivityPanel({ activity, teams, isAgentRunning, onEndTeam, onOpenBoard }) {
  const { t } = useTranslation();
  const [collapsed, setCollapsed] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const counts = agentCounts(activity);

  useEffect(() => {
    if (!isAgentRunning || !counts.active) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [isAgentRunning, counts.active]);

  if (!hasAuxiliaryAgents(activity, teams)) return null;
  const rows = groupAgents(activity, teams);
  const kinds = Object.entries(counts.byKind)
    .map(([kind, count]) => t('agentPanel.kindCount', '{{count}} {{kind}}', { count, kind: t(`agentPanel.kindPlural.${kind}`, kind) }))
    .join(' · ');

  return (
    <div
      className="agent-activity-panel"
      role="region"
      aria-label={t('agentPanel.title', 'Agents')}
      style={{
        border: '1px solid var(--vscode-border)',
        borderRadius: '6px',
        margin: '6px 8px',
        background: 'var(--vscode-sidebar-bg)',
        maxHeight: '40vh',
        overflowY: 'auto',
      }}
    >
      <button
        type="button"
        onClick={() => setCollapsed(c => !c)}
        aria-expanded={!collapsed}
        style={{
          display: 'flex', alignItems: 'center', gap: '6px', width: '100%', padding: '5px 8px',
          background: 'transparent', border: 'none', color: 'var(--vscode-text-fg)', cursor: 'pointer',
          fontSize: '12px', textAlign: 'left',
        }}
      >
        {collapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
        <Bot size={13} aria-hidden="true" />
        <span style={{ fontWeight: 600 }}>{t('agentPanel.title', 'Agents')}</span>
        <span style={{ color: 'var(--vscode-text-muted)' }}>
          {t('agentPanel.summary', '{{active}} working · {{ended}} finished', { active: counts.active, ended: counts.ended })}
          {kinds ? ` — ${kinds}` : ''}
        </span>
      </button>
      {!collapsed && rows.map(row => (row.type === 'team'
        ? <TeamGroup key={`team-${row.teamId}`} row={row} now={now} onEndTeam={onEndTeam} onOpenBoard={onOpenBoard} />
        : <AgentRow key={row.agent.id} agent={row.agent} now={now} />
      ))}
    </div>
  );
}
