import React, { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { LayoutList, X } from 'lucide-react';

import FloatingAgentWindow from './FloatingAgentWindow';
import { FormattedMessage } from '../utils/formatMessage';
import { teamRoles } from '../utils/agentActivity.js';

/**
 * A team's shared board, live (PROJECT_DESIGN 2.35).
 *
 * Unlike the plan window it shares its shell with, nothing waits on this one,
 * so it can be closed; it floats so the user can read the project while the
 * team works.
 */
export default function TeamBoardWindow({ team, onClose, onEndTeam, projectPath }) {
  const { t } = useTranslation();
  const bottomRef = useRef(null);
  const postCount = team?.posts?.length || 0;

  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ block: 'end' });
  }, [postCount]);

  if (!team) return null;
  const roles = teamRoles(team);
  const running = team.status === 'running';

  return (
    <FloatingAgentWindow
      ariaLabel={t('teamBoard.title', 'Team board')}
      title={t('teamBoard.titleWithName', 'Board — {{title}}', { title: team.title || team.teamId })}
      icon={<LayoutList size={16} aria-hidden="true" />}
      rectStorageKey="teamBoardWindowRect"
      collapsedStorageKey="teamBoardWindowCollapsed"
      collapseLabel={t('teamBoard.collapse', 'Collapse')}
      expandLabel={t('teamBoard.expand', 'Expand')}
      dragHint={t('planReview.dragHint', 'Drag to move')}
      resizeHint={t('planReview.resizeHint', 'Drag to resize')}
      renderHeaderActions={() => (
        <button
          type="button"
          onClick={onClose}
          aria-label={t('teamBoard.close', 'Close')}
          title={t('teamBoard.close', 'Close')}
          style={{ background: 'transparent', border: 'none', color: 'var(--vscode-text-fg)', cursor: 'pointer', padding: '2px' }}
        >
          <X size={14} />
        </button>
      )}
    >
      <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
        <div style={{ padding: '8px 12px', fontSize: '12px', color: 'var(--vscode-descriptionForeground)', borderBottom: '1px solid var(--vscode-border)' }}>
          {team.goal && <div><strong>{t('teamBoard.goal', 'Goal')}:</strong> {team.goal}</div>}
          {team.consensus && <div><strong>{t('teamBoard.consensus', 'Consensus')}:</strong> {team.consensus}</div>}
          {team.model && <div><strong>{t('teamBoard.model', 'Model')}:</strong> {team.model}</div>}
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: '8px 12px', minHeight: 0 }}>
          {postCount === 0 && (
            <div style={{ color: 'var(--vscode-text-muted)', fontSize: '12px' }}>{t('teamBoard.empty', 'No posts yet.')}</div>
          )}
          {(team.posts || []).map(post => (
            <div
              key={post.id}
              style={{
                margin: '0 0 10px',
                padding: '8px 10px',
                borderRadius: '6px',
                border: '1px solid var(--vscode-border)',
                background: post.kind === 'system' ? 'transparent' : 'var(--vscode-input-bg)',
                opacity: post.kind === 'system' ? 0.75 : 1,
              }}
            >
              <div style={{ display: 'flex', gap: '8px', fontSize: '11px', color: 'var(--vscode-text-muted)', marginBottom: '4px' }}>
                <span>#{post.id}</span>
                <span style={{ fontWeight: 600, color: 'var(--vscode-text-fg)' }}>
                  {post.author === 'system' ? t('teamBoard.system', 'System') : (roles[post.author] || post.author)}
                </span>
                {post.author !== 'system' && roles[post.author] && <span>({post.author})</span>}
                {post.kind === 'note' && <span>{t('teamBoard.note', 'note')}</span>}
                <span style={{ flex: 1 }} />
                <span>{t('teamBoard.round', 'round {{round}}', { round: post.round })}</span>
              </div>
              <div style={{ fontSize: '13px' }}>
                <FormattedMessage content={post.content} projectPath={projectPath} />
              </div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>
        {running && (
          <div style={{ padding: '8px 12px', borderTop: '1px solid var(--vscode-border)', display: 'flex', justifyContent: 'flex-end' }}>
            <button type="button" className="vscode-button-secondary" onClick={() => onEndTeam?.(team.teamId)}>
              {t('agentPanel.endTeam', 'End team, use partial result')}
            </button>
          </div>
        )}
      </div>
    </FloatingAgentWindow>
  );
}
