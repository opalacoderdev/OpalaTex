// The reasoning effort one chat asks for in place of its model's catalog value.
//
// The levels mirror opalatex/reasoning_effort.py: CHAT_REASONING_EFFORTS is
// every level a chat may store, DEFAULT_OFFERED_REASONING_EFFORTS what the
// selector offers for models that declare no `supported_reasoning_efforts`.
// The empty string is the absence of an override: the chat follows the model's
// catalog entry.

export const CHAT_REASONING_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];
export const DEFAULT_OFFERED_REASONING_EFFORTS = ['low', 'medium', 'high', 'xhigh'];

export function normalizeChatReasoningEffort(value) {
  const effort = String(value || '').trim().toLowerCase();
  return CHAT_REASONING_EFFORTS.includes(effort) ? effort : '';
}

// The effort stored for a chat, as `/api/chat/list` reports it on each chat.
export function chatReasoningEffort(chats, chatId) {
  const chat = (chats || []).find(candidate => candidate?.id === chatId);
  return normalizeChatReasoningEffort(chat?.reasoning_effort);
}

export function withChatReasoningEffort(chats, chatId, effort) {
  const stored = normalizeChatReasoningEffort(effort);
  return (chats || []).map(chat => (
    chat?.id === chatId ? { ...chat, reasoning_effort: stored } : chat
  ));
}

// What the catalog says about a model's reasoning: whether it reasons at all
// (the override only reaches a model that declares it) and the effort the chat
// falls back to when it sets none.
export function catalogReasoning(globalModels, modelId) {
  const model = (globalModels || []).find(candidate => candidate?.id === modelId);
  return {
    supportsThinking: Boolean(model?.supports_thinking),
    effort: String(model?.reasoning_effort || '').trim().toLowerCase(),
    // The levels the provider accepts for this model; empty when undeclared.
    supportedEfforts: (Array.isArray(model?.supported_reasoning_efforts)
      ? model.supported_reasoning_efforts
      : []
    ).map(level => String(level || '').trim().toLowerCase())
      .filter(level => CHAT_REASONING_EFFORTS.includes(level)),
  };
}

// The levels a chat may pick: its effort reaches every reasoning model of the
// chat (orchestrator and worker) at once, so a level is offered only when each
// model that declares a list accepts it. Mirrors `offered_reasoning_efforts`
// in opalatex/reasoning_effort.py.
export function offeredReasoningEfforts(catalogs) {
  const declared = (catalogs || [])
    .filter(catalog => catalog?.supportsThinking && catalog.supportedEfforts?.length)
    .map(catalog => catalog.supportedEfforts);
  if (!declared.length) return [...DEFAULT_OFFERED_REASONING_EFFORTS];
  return CHAT_REASONING_EFFORTS.filter(level => declared.every(levels => levels.includes(level)));
}
