// Settings > External agents: OpalaTex's plugin in each coding agent, and
// sharing the agents' conversations with the mobile app
// (opalatex/agent_clis.py, opalatex/external_transcripts.py,
// docs/specs/external_agents.md).
//
// Nothing changes without the user's word: installing or removing a plugin
// runs the agent's own commands, shown first; sharing the conversations says
// what is copied to the cloud and what is not before it is turned on.

import { pluginQuestion } from './agentLauncher.js';

export const AGENT_PLUGINS_PATH = '/api/external-agents/plugins';
export const EXTERNAL_TRANSCRIPTS_PATH = '/api/settings/external-transcripts';
export const EXTERNAL_TRANSCRIPTS_REMOVE_PATH = '/api/settings/external-transcripts/remove';

async function postJson(fetchImpl, url, body) {
  const response = await fetchImpl(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

/** What the settings row says about one agent's plugin. */
export function pluginStatus(t, item) {
  switch (item.state) {
    case 'installed':
      return t('agentPlugins.installed', 'Plugin installed: checkpoints in every session.');
    case 'missing':
      return t('agentPlugins.missing', 'Plugin not installed.');
    case 'different':
      if (item.reason === 'disabled') {
        return t('agentPlugins.disabled', 'Plugin installed but disabled in {{agent}}.', { agent: item.label });
      }
      if (item.reason === 'server') {
        return t('agentPlugins.serverMissing', 'The OpalaTex MCP server is not registered in {{agent}}: install again.', { agent: item.label });
      }
      return t('agentPlugins.outdated', 'Plugin out of date (OpalaTex moved or was updated): install it again.');
    case 'not_found':
      return t('agentPlugins.notFound', '{{agent}} was not found on the terminal\'s PATH.', { agent: item.label });
    default:
      return item.error || t('agentPlugins.unknown', 'Could not read {{agent}}\'s plugins.', { agent: item.label });
  }
}

/** Which button a row offers: install, reinstall, remove or none. */
export function pluginAction(item) {
  if (item.state === 'missing') return 'install';
  if (item.state === 'different') return 'reinstall';
  if (item.state === 'installed') return 'remove';
  return null;
}

export function sharingQuestion(t) {
  return t('agentPlugins.shareQuestion', 'When an external agent ends a turn in a project open in OpalaTex, OpalaTex copies that session\'s conversation into the project (.opalatex/session/external/), and the cloud sync uploads it to your Google Drive so the mobile app can show it.\n\nCopied: your messages, the agent\'s answers, and one line per tool it used, with the file it worked on.\nNot copied: what the tools returned, the agent\'s reasoning, command lines and file contents.\n\nIt needs the cloud sync with "Conversations and history" on. Only conversations from now on are copied. Turning this off stops new copies; it does not delete the ones already uploaded (use "Remove shared conversations" for that). Turn it on?');
}

export async function fetchPlugins(fetchImpl) {
  const response = await fetchImpl(AGENT_PLUGINS_PATH);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload.agents || [];
}

/**
 * Install, reinstall or remove one agent's plugin after asking. Resolves to
 * true when it changed, false when the user declined.
 */
export async function changePlugin(item, action, { fetchImpl, confirm, t }) {
  const removing = action === 'remove';
  const commands = (removing ? item.remove_command_lines : item.command_lines) || [];
  const question = removing
    ? t('agentPlugins.removeQuestion', 'Remove the OpalaTex plugin from {{agent}}? OpalaTex runs:\n\n{{commands}}\n\nAfter that, {{agent}}\'s turns are no longer checkpointed, and sessions not opened from OpalaTex no longer connect to it.', { agent: item.label, commands: commands.join('\n') })
    : pluginQuestion(t, item.label, commands, item.state);
  const agree = await confirm(
    question,
    removing
      ? t('agentPlugins.removeTitle', 'Remove the OpalaTex plugin from {{agent}}', { agent: item.label })
      : t('agentLauncher.pluginTitle', 'Install the OpalaTex plugin in {{agent}}', { agent: item.label }),
    { okLabel: removing ? t('agentPlugins.remove', 'Remove') : t('agentLauncher.pluginOk', 'Install') },
  );
  if (!agree) return false;
  await postJson(fetchImpl, `${AGENT_PLUGINS_PATH}/${removing ? 'uninstall' : 'install'}`, { agent: item.id, consent: true });
  return true;
}

export async function fetchSharing(fetchImpl) {
  const response = await fetchImpl(EXTERNAL_TRANSCRIPTS_PATH);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

/** Turn sharing on (after asking) or off. Resolves to the stored state, or null when declined. */
export async function setSharing(share, { fetchImpl, confirm, t }) {
  if (share) {
    const agree = await confirm(sharingQuestion(t), t('agentPlugins.shareTitle', 'Share agents\' conversations with the mobile app'), {
      okLabel: t('agentPlugins.shareOk', 'Turn on'),
    });
    if (!agree) return null;
  }
  return postJson(fetchImpl, EXTERNAL_TRANSCRIPTS_PATH, { share });
}

/** Delete the project's shared copies (after asking). Resolves to how many, or null when declined. */
export async function removeShared(projectPath, { fetchImpl, confirm, t }) {
  const agree = await confirm(
    t('agentPlugins.removeSharedQuestion', 'Delete the copies of external agents\' conversations from this project (.opalatex/session/external/)? The next cloud sync deletes them from Google Drive too, and the mobile app stops showing them. The agents\' own records on this computer are not touched.'),
    t('agentPlugins.removeSharedTitle', 'Remove shared conversations'),
    { okLabel: t('agentPlugins.remove', 'Remove') },
  );
  if (!agree) return null;
  const payload = await postJson(fetchImpl, EXTERNAL_TRANSCRIPTS_REMOVE_PATH, { projectPath });
  return payload.removed ?? 0;
}
