// Where the IDE layout puts its surfaces, given which of them the user keeps.
//
// The IDE layout is the window's default arrangement: workspace files on the
// left, the editor in the centre, the terminal under it and the chat on the
// right. Every one of them can be hidden — the workspace, the terminal and the
// chat with their status-bar toggles, the editor with its own — and the
// terminal can take the chat's place on the right instead of sitting under the
// editor (`terminalPosition`).
//
// The right-hand side is one slot with one occupant when the terminal is there:
// chat or terminal, never both. Whichever was asked for last takes it
// (`resolveRightSlot`); when nothing says which, the chat does.
//
// A hidden editor gives the centre to the next surface on screen: the terminal
// when it is shown, otherwise whatever holds the right slot, otherwise nothing
// (`empty`, the layout's own empty state).
//
// This module only decides placement. App.jsx applies it as CSS over the
// panels' existing positions in the React tree — the terminal panel owns live
// xterm instances and must never be reparented (PROJECT_DESIGN.md §2.9).

import { preferenceStorage } from './preferences.js';

export const TERMINAL_POSITIONS = ['bottom', 'right'];
export const DEFAULT_TERMINAL_POSITION = 'bottom';

/** `position` when it is a known terminal position, the default otherwise. */
export const normalizeTerminalPosition = (position) => (
  TERMINAL_POSITIONS.includes(position) ? position : DEFAULT_TERMINAL_POSITION
);

/**
 * Where each surface of the IDE layout goes.
 *
 *   editor   — shown in the centre or not.
 *   terminal — 'bottom' (docked under the centre, collapsing to its tab strip),
 *              'right' (the chat's slot), 'center', or null (not on screen).
 *   chat     — 'right', 'center', or null.
 *   empty    — nothing occupies the centre.
 */
export function ideArrangement({ editorVisible, terminalVisible, terminalPosition, chatVisible }) {
  const position = normalizeTerminalPosition(terminalPosition);

  if (position === 'bottom') {
    if (editorVisible) {
      return { editor: true, terminal: 'bottom', chat: chatVisible ? 'right' : null, empty: false };
    }
    if (terminalVisible) {
      return { editor: false, terminal: 'center', chat: chatVisible ? 'right' : null, empty: false };
    }
    if (chatVisible) return { editor: false, terminal: null, chat: 'center', empty: false };
    // The collapsed terminal keeps its tab strip under the empty state, as it
    // does under the editor, so it can be reopened where it lives.
    return { editor: false, terminal: 'bottom', chat: null, empty: true };
  }

  // The right slot has one occupant; the chat wins when both are flagged.
  const occupant = chatVisible ? 'chat' : terminalVisible ? 'terminal' : null;
  const place = editorVisible ? 'right' : 'center';
  return {
    editor: Boolean(editorVisible),
    terminal: occupant === 'terminal' ? place : null,
    chat: occupant === 'chat' ? place : null,
    empty: !editorVisible && occupant === null,
  };
}

/**
 * Keep the right slot to one occupant. `prev` and `next` are
 * `{ chatVisible, terminalVisible }` before and after a change. Returns the
 * flag to turn off — `{ chatVisible: false }` or `{ terminalVisible: false }` —
 * or null when nothing has to change.
 *
 * The terminal takes the slot only when it is what was just shown while the
 * chat was already there; in every other case (the chat was just shown, both
 * appeared at once, the terminal was moved to the right beside an open chat)
 * the chat keeps it.
 */
export function resolveRightSlot(prev, next, terminalPosition) {
  if (normalizeTerminalPosition(terminalPosition) !== 'right') return null;
  if (!next.chatVisible || !next.terminalVisible) return null;
  const terminalJustShown = !prev.terminalVisible;
  const chatWasShown = Boolean(prev.chatVisible);
  if (terminalJustShown && chatWasShown) return { chatVisible: false };
  return { terminalVisible: false };
}

export const TERMINAL_POSITION_STORAGE_KEY = 'ide.terminalPosition';

// The backend-owned preference store (see utils/preferences.js).
const defaultStorage = () => preferenceStorage;

/** The stored terminal position, or the default. */
export const readTerminalPosition = (storage = defaultStorage()) => {
  let stored = null;
  try {
    stored = storage?.getItem(TERMINAL_POSITION_STORAGE_KEY) ?? null;
  } catch (_) {
    stored = null;
  }
  return normalizeTerminalPosition(stored);
};

export const writeTerminalPosition = (position, storage = defaultStorage()) => {
  try {
    storage?.setItem(TERMINAL_POSITION_STORAGE_KEY, normalizeTerminalPosition(position));
  } catch (_) {
    // Storage can be unavailable; the position then lasts for the session.
  }
};
