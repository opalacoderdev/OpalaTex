/**
 * Conversations of coding agents that ran on a computer, outside OpalaTex
 * (Claude Code, Antigravity CLI), mirrored into the project by the desktop
 * when its user shares them (opalatex/external_transcripts.py,
 * docs/specs/chats_export.md §7).
 *
 * One file per agent session, `.opalatex/session/external/<agent>-<session>.json`,
 * written only by the computer the agent ran on. The phone reads them and
 * never writes them: they are shown read-only, and "continue in a new chat"
 * copies one into a chat of the phone (turn.js `branchChat`), which runs on
 * the phone's model and does not reach the agent.
 */

export const EXTERNAL_DIR = '.opalatex/session/external';
export const EXTERNAL_VERSION = 1;

/** True for a project path that names an external agent's conversation. */
export function isExternalTranscriptPath(path) {
  const prefix = `${EXTERNAL_DIR}/`;
  if (!String(path).startsWith(prefix)) return false;
  const name = String(path).slice(prefix.length);
  return Boolean(name) && !name.includes('/') && name.endsWith('.json') && !name.startsWith('.');
}

/**
 * `{ ok: true }` for a document this app can show, else `{ ok: false, reason }`
 * with reason `newer-format` or `malformed`.
 */
export function validateExternal(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return { ok: false, reason: 'malformed' };
  if (Number(doc.version || 0) > EXTERNAL_VERSION) return { ok: false, reason: 'newer-format' };
  if (Number(doc.version) !== EXTERNAL_VERSION) return { ok: false, reason: 'malformed' };
  if (typeof doc.agent !== 'string' || !doc.agent || typeof doc.session !== 'string' || !doc.session) {
    return { ok: false, reason: 'malformed' };
  }
  if (!Array.isArray(doc.messages)) return { ok: false, reason: 'malformed' };
  return { ok: true };
}

export function externalChatId(doc) {
  return `external:${doc.agent}-${doc.session}`;
}

/**
 * One read-only chat per document, shaped like the other chats of the
 * conversation (conversation.js), plus `external`: who wrote it.
 */
export function externalChats(docs) {
  const chats = [];
  for (const doc of docs) {
    const id = externalChatId(doc);
    const messages = doc.messages
      .filter((message) => message && (message.role === 'user' || message.role === 'assistant'))
      .map((message, index) => ({
        key: `${id}:${message.id || index}`,
        chat_id: id,
        role: message.role,
        content: String(message.content ?? ''),
        timestamp: String(message.created_at || ''),
        tools: Array.isArray(message.tools) ? message.tools.map(String) : [],
        thoughts: '',
        origin: 'external',
      }));
    const last = messages[messages.length - 1];
    chats.push({
      id,
      name: doc.title || doc.agent_label || doc.agent,
      created_at: String(doc.started_at || ''),
      agent_state: '{}',
      core_memory: '',
      origin: 'external',
      external: {
        agent: doc.agent,
        label: doc.agent_label || doc.agent,
        truncated: doc.truncated === true,
        skipped: Number(doc.skipped_records || 0),
      },
      messages,
      updated_at: String(last?.timestamp || doc.updated_at || doc.started_at || ''),
    });
  }
  return chats;
}

/**
 * A message of an external conversation as a copy for the phone's chat: the
 * tool lines, which only exist here, are kept at the end of the answer so the
 * phone's model knows what the agent did.
 */
export function withToolLines(message, label) {
  if (!message.tools?.length) return message;
  const lines = message.tools.map((tool) => `- ${tool}`).join('\n');
  const content = message.content ? `${message.content}\n\n${label}\n${lines}` : `${label}\n${lines}`;
  return { ...message, content };
}
