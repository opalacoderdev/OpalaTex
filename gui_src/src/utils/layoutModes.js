// Which layout modes keep the editor and its preview on screen.
//
// Three of them do: `ide`, `studio` and `study` (where the editor shows a PDF
// to read). The chat-first layouts (`chat`,
// `chat-bottom`) put a conversation where the editor would be, `review` puts
// the checkpoint sidebar there, and `cli` gives the whole centre to the
// terminal. Opening a file only has to leave the layouts that hide the editor
// (`App.jsx`'s `revealEditorLayout`), so picking a file in the explorer never
// drops the user out of the studio or the study layout; from the CLI layout, which has no editor to
// show it in, it moves to the IDE layout.

export const EDITOR_LAYOUTS = ['ide', 'studio', 'study'];

const EDITOR_LAYOUT_SET = new Set(EDITOR_LAYOUTS);

/** Does `mode` render the editor panel? */
export const layoutShowsEditor = (mode) => EDITOR_LAYOUT_SET.has(mode);

/**
 * The layout to be in after a file is opened: the current one when it already
 * shows the editor, and the IDE layout otherwise.
 */
export const layoutAfterOpeningFile = (mode) => (layoutShowsEditor(mode) ? mode : 'ide');

// The panels a layout can offer around (and as) its centre, and what each one can
// do there. The window's panel toggles (`LayoutControls`, in the status bar),
// their shortcuts and the Activity Bar all read these, so a toggle is never
// offered where the layout has nothing to show or hide.
//
//   workspace — the left sidebar. `docked`: the explorer/source-control
//     sidebar (the editor layouts and the CLI layout). `chat-sidebar`: the
//     chat-first layouts' own sidebar, the chat list above the workspace
//     explorer. `null`: none (the review layout, whose centre is the
//     checkpoint list).
//   terminal — the bottom panel. `toggle`: shown and collapsed at will.
//     `pinned`: it is the layout itself (CLI), so it cannot be collapsed or
//     maximized. `null`: not rendered (chat, review).
//   chat — `toggle`: a panel shown and hidden at will. `layout`: the chat is
//     the layout itself (chat, chat-bottom). `null`: not rendered (review).
//   editor — `toggle`: hidden at will, its place going to the next surface on
//     screen (the IDE layout; utils/ideArrangement.js). `layout`: always shown,
//     since the layout is built around it (studio, study). `null`: not rendered.
const PANELS = {
  ide: { workspace: 'docked', editor: 'toggle', terminal: 'toggle', chat: 'toggle' },
  studio: { workspace: 'docked', editor: 'layout', terminal: 'toggle', chat: 'toggle' },
  study: { workspace: 'docked', editor: 'layout', terminal: 'toggle', chat: 'toggle' },
  cli: { workspace: 'docked', editor: null, terminal: 'pinned', chat: 'toggle' },
  chat: { workspace: 'chat-sidebar', editor: null, terminal: null, chat: 'layout' },
  'chat-bottom': { workspace: 'chat-sidebar', editor: null, terminal: 'toggle', chat: 'layout' },
  review: { workspace: null, editor: null, terminal: null, chat: null },
};

const NO_PANELS = { workspace: null, editor: null, terminal: null, chat: null };

/** What the workspace sidebar, the terminal and the chat can do in `mode`. */
export const layoutPanels = (mode) => PANELS[mode] || NO_PANELS;

/** Does `mode` dock the explorer/source-control sidebar? */
export const layoutHasDockedSidebar = (mode) => layoutPanels(mode).workspace === 'docked';

/** Does `mode` dock the chat-list + explorer sidebar? */
export const layoutHasChatSidebar = (mode) => layoutPanels(mode).workspace === 'chat-sidebar';

/** Is the terminal the layout itself in `mode` (CLI)? */
export const layoutPinsTerminal = (mode) => layoutPanels(mode).terminal === 'pinned';

/** Can the terminal be shown/collapsed in `mode`? */
export const layoutAllowsTerminalToggle = (mode) => layoutPanels(mode).terminal === 'toggle';

/** Can the chat panel be shown/hidden in `mode`? */
export const layoutAllowsChatToggle = (mode) => layoutPanels(mode).chat === 'toggle';

/** Can the editor be hidden in `mode`? */
export const layoutAllowsEditorToggle = (mode) => layoutPanels(mode).editor === 'toggle';

/** Can the terminal be moved to the chat's slot on the right in `mode`? */
export const layoutAllowsTerminalRight = (mode) => mode === 'ide';

// Every layout the window has, in the order the layout selector lists them.
// The agent's `set_layout` tool offers these same names (opalatex/tools.py
// IDE_LAYOUTS).
export const LAYOUT_MODES = ['ide', 'studio', 'study', 'cli', 'chat', 'chat-bottom', 'review'];

/**
 * What entering `mode` sets besides the mode itself; a field left out is left
 * as it is.
 *
 *   - The studio is a four-surface layout, so it opens with all four on screen
 *     — except the workspace explorer, which starts retracted because the
 *     layout exists to give the document the width. It names its bottom cell
 *     the terminal, so that cell opens on the terminal rather than on whichever
 *     tab was last read there.
 *   - The CLI layout gives the whole area to the terminal: the workspace
 *     sidebar and the chat start retracted, and the centre opens on the
 *     terminal tab. Both panels can then be expanded beside it.
 *   - The study layout makes the window a PDF reader: the PDF fills the
 *     centre with the chat beside it, to ask about what is being read; the
 *     workspace sidebar and the terminal start retracted. Which PDF it shows
 *     is `App.jsx`'s business (utils/studyLayout.js).
 *   - The review layout replaces the sidebar with its checkpoint list.
 */
export function layoutEntry(mode) {
  if (mode === 'studio') {
    return { sidebarTab: null, chatVisible: true, terminalCollapsed: false, bottomTab: 'terminal' };
  }
  if (mode === 'study') return { sidebarTab: null, chatVisible: true, terminalCollapsed: true };
  if (mode === 'cli') return { sidebarTab: null, chatVisible: false, bottomTab: 'terminal' };
  if (mode === 'review') return { sidebarTab: null };
  return {};
}

/** Switch to `mode` the way the layout selector does (see `layoutEntry`). */
export function enterLayout(mode, {
  setLayoutMode,
  setActiveSidebarTab,
  setIsChatVisible,
  setIsTerminalCollapsed,
  setActiveBottomTab,
}) {
  const entry = layoutEntry(mode);
  setLayoutMode(mode);
  if ('sidebarTab' in entry) setActiveSidebarTab(entry.sidebarTab);
  if ('chatVisible' in entry) setIsChatVisible(entry.chatVisible);
  if ('terminalCollapsed' in entry) setIsTerminalCollapsed(entry.terminalCollapsed);
  if ('bottomTab' in entry) setActiveBottomTab(entry.bottomTab);
}
