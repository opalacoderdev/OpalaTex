import React from 'react';
import {
  changePlugin,
  fetchPlugins,
  fetchSharing,
  pluginAction,
  pluginStatus,
  removeShared,
  setSharing,
} from '../../utils/agentPlugins.js';

const hintStyle = { fontSize: '11px', color: 'var(--vscode-descriptionForeground)' };
const errorStyle = { fontSize: '11px', color: 'var(--vscode-errorForeground)' };

/**
 * Settings > External agents, below the access switch: OpalaTex's plugin in
 * each coding agent, and sharing their conversations with the mobile app
 * (utils/agentPlugins.js).
 */
export default function ExternalAgentsPanel({ t, showConfirm, showAlert, projectPath }) {
  const [agents, setAgents] = React.useState(null);
  const [loadError, setLoadError] = React.useState('');
  const [busy, setBusy] = React.useState('');
  const [sharing, setSharingState] = React.useState({ share: false, last_error: null });

  const deps = React.useMemo(() => ({
    fetchImpl: (...args) => fetch(...args),
    confirm: (message, title, options) => showConfirm(message, title, options),
    t,
  }), [showConfirm, t]);

  const load = React.useCallback(() => {
    setLoadError('');
    fetchPlugins(deps.fetchImpl)
      .then(setAgents)
      .catch((error) => setLoadError(error.message));
    fetchSharing(deps.fetchImpl).then(setSharingState).catch(() => { });
  }, [deps]);

  React.useEffect(() => { load(); }, [load]);

  const run = async (key, task) => {
    setBusy(key);
    try {
      await task();
    } catch (error) {
      await showAlert(error.message, t('agentPlugins.failedTitle', 'External agents'));
    } finally {
      setBusy('');
    }
  };

  const onPlugin = (item, action) => run(item.id, async () => {
    if (await changePlugin(item, action === 'remove' ? 'remove' : 'install', deps)) load();
  });

  const onShare = (share) => run('share', async () => {
    const stored = await setSharing(share, deps);
    if (stored) setSharingState(stored);
  });

  const onRemoveShared = () => run('remove-shared', async () => {
    const removed = await removeShared(projectPath, deps);
    if (removed !== null) {
      await showAlert(
        t('agentPlugins.removedShared', '{{count}} shared conversations removed from this project.', { count: removed }),
        t('agentPlugins.removeSharedTitle', 'Remove shared conversations'),
      );
    }
  });

  const actionLabel = {
    install: t('agentPlugins.install', 'Install plugin'),
    reinstall: t('agentPlugins.reinstall', 'Install again'),
    remove: t('agentPlugins.remove', 'Remove'),
  };

  return (
    <div className="flex flex-col" style={{ gap: '6px' }}>
      <span style={{ fontSize: '11px', color: 'var(--vscode-text-subtle)' }}>
        {t('agentPlugins.title', 'OpalaTex plugin in each agent: the server and a Review checkpoint of every turn, in every session of the agent, started from OpalaTex or from any terminal.')}
      </span>
      {loadError && <span style={errorStyle}>{loadError}</span>}
      {!agents && !loadError && <span style={hintStyle}>{t('agentLauncher.looking', 'Looking for installed agents…')}</span>}
      {(agents || []).map((item) => {
        const action = pluginAction(item);
        return (
          <div key={item.id} style={{ display: 'flex', alignItems: 'center', gap: '8px', justifyContent: 'space-between' }}>
            <div className="flex flex-col" style={{ gap: '2px', minWidth: 0 }}>
              <span style={{ fontSize: '12px', color: 'var(--vscode-text-fg)' }}>{item.label}</span>
              <span style={item.state === 'unknown' ? errorStyle : hintStyle}>{pluginStatus(t, item)}</span>
            </div>
            {action && (
              <button
                type="button"
                className="vscode-button-secondary"
                disabled={Boolean(busy)}
                onClick={() => onPlugin(item, action)}
              >
                {busy === item.id ? t('agentPlugins.working', 'Working…') : actionLabel[action]}
              </button>
            )}
          </div>
        );
      })}

      <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '12px', color: 'var(--vscode-text-fg)', marginTop: '6px' }}>
        <input
          type="checkbox"
          checked={!!sharing.share}
          disabled={busy === 'share'}
          onChange={(e) => onShare(e.target.checked)}
        />
        {t('agentPlugins.share', 'Share external agents\' conversations with the mobile app')}
      </label>
      <span style={hintStyle}>
        {t('agentPlugins.shareHint', 'Copies your messages, the answers and one line per tool into the project, which the cloud sync uploads to your Google Drive. Never tool output, reasoning, command lines or file contents. Off by default.')}
      </span>
      {sharing.last_error && (
        <span style={errorStyle}>
          {t('agentPlugins.shareError', 'The last conversation was not copied: {{error}}', { error: sharing.last_error.error })}
        </span>
      )}
      {projectPath && (
        <div>
          <button type="button" className="vscode-button-secondary" disabled={Boolean(busy)} onClick={onRemoveShared}>
            {t('agentPlugins.removeSharedTitle', 'Remove shared conversations')}
          </button>
        </div>
      )}
    </div>
  );
}
