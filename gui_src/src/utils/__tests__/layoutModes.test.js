import test from 'node:test';
import assert from 'node:assert/strict';

import {
  EDITOR_LAYOUTS,
  LAYOUT_MODES,
  enterLayout,
  layoutAfterOpeningFile,
  layoutAllowsChatToggle,
  layoutAllowsEditorToggle,
  layoutAllowsTerminalRight,
  layoutAllowsTerminalToggle,
  layoutHasChatSidebar,
  layoutHasDockedSidebar,
  layoutPanels,
  layoutPinsTerminal,
  layoutShowsEditor,
} from '../layoutModes.js';

test('the layouts that show the editor are the IDE, the studio and the study layout', () => {
  assert.deepEqual(EDITOR_LAYOUTS, ['ide', 'studio', 'study']);
  for (const mode of EDITOR_LAYOUTS) assert.equal(layoutShowsEditor(mode), true);
});

test('the chat-first, CLI and review layouts do not show the editor', () => {
  for (const mode of ['chat', 'chat-bottom', 'cli', 'review']) {
    assert.equal(layoutShowsEditor(mode), false);
  }
});

test('an unknown or missing mode is treated as not showing the editor', () => {
  assert.equal(layoutShowsEditor(undefined), false);
  assert.equal(layoutShowsEditor('chat-compare'), false);
  assert.equal(layoutShowsEditor('document'), false);
});

test('the editor layouts and the CLI layout dock the workspace sidebar', () => {
  for (const mode of ['ide', 'studio', 'study', 'cli']) assert.equal(layoutHasDockedSidebar(mode), true);
  for (const mode of ['chat', 'chat-bottom', 'review', undefined]) {
    assert.equal(layoutHasDockedSidebar(mode), false);
  }
});

test('only the CLI layout pins the terminal', () => {
  assert.equal(layoutPinsTerminal('cli'), true);
  for (const mode of ['ide', 'studio', 'chat', 'chat-bottom', 'review', undefined]) {
    assert.equal(layoutPinsTerminal(mode), false);
  }
});

test('opening a file keeps a layout that already shows the editor', () => {
  assert.equal(layoutAfterOpeningFile('studio'), 'studio');
  assert.equal(layoutAfterOpeningFile('study'), 'study');
  assert.equal(layoutAfterOpeningFile('ide'), 'ide');
});

test('opening a file leaves a layout that hides the editor', () => {
  for (const mode of ['chat', 'chat-bottom', 'cli', 'review', undefined]) {
    assert.equal(layoutAfterOpeningFile(mode), 'ide');
  }
});

test('the chat can be toggled in the layouts that dock it as a panel', () => {
  for (const mode of ['ide', 'studio', 'study', 'cli']) {
    assert.equal(layoutAllowsChatToggle(mode), true);
  }
});

test('the chat cannot be toggled where it is the layout or is not rendered', () => {
  // The review layout renders no chat, so its toggle would flip a flag that
  // shows nothing.
  for (const mode of ['chat', 'chat-bottom', 'review', undefined]) {
    assert.equal(layoutAllowsChatToggle(mode), false);
  }
});

test('the terminal can be toggled only where the bottom panel is docked', () => {
  for (const mode of ['ide', 'studio', 'study', 'chat-bottom']) {
    assert.equal(layoutAllowsTerminalToggle(mode), true);
  }
  // Pinned in the CLI layout, not rendered in the chat and review layouts.
  for (const mode of ['cli', 'chat', 'review', undefined]) {
    assert.equal(layoutAllowsTerminalToggle(mode), false);
  }
});

test('every layout declares its four panels', () => {
  const workspace = new Set(['docked', 'chat-sidebar', null]);
  const editor = new Set(['toggle', 'layout', null]);
  const terminal = new Set(['toggle', 'pinned', null]);
  const chat = new Set(['toggle', 'layout', null]);
  for (const mode of LAYOUT_MODES) {
    const panels = layoutPanels(mode);
    assert.ok(workspace.has(panels.workspace), `${mode} workspace`);
    assert.ok(terminal.has(panels.terminal), `${mode} terminal`);
    assert.ok(chat.has(panels.chat), `${mode} chat`);
    assert.ok(editor.has(panels.editor), `${mode} editor`);
  }
  assert.deepEqual(layoutPanels('nonexistent'), { workspace: null, editor: null, terminal: null, chat: null });
});

test('the review layout offers no panel toggles', () => {
  assert.deepEqual(layoutPanels('review'), { workspace: null, editor: null, terminal: null, chat: null });
});

test('only the IDE layout lets the editor be hidden and the terminal take the chat slot', () => {
  assert.equal(layoutAllowsEditorToggle('ide'), true);
  assert.equal(layoutAllowsTerminalRight('ide'), true);
  for (const mode of ['studio', 'study', 'cli', 'chat', 'chat-bottom', 'review', undefined]) {
    assert.equal(layoutAllowsEditorToggle(mode), false, `${mode} editor toggle`);
    assert.equal(layoutAllowsTerminalRight(mode), false, `${mode} terminal right`);
  }
  // The layouts built around the editor always show it.
  assert.equal(layoutPanels('studio').editor, 'layout');
  assert.equal(layoutPanels('study').editor, 'layout');
});

test('the chat-first layouts dock the chat-list sidebar', () => {
  for (const mode of ['chat', 'chat-bottom']) {
    assert.equal(layoutHasChatSidebar(mode), true);
  }
});

test('no other layout docks the chat-list sidebar', () => {
  for (const mode of ['ide', 'studio', 'study', 'cli', 'review', undefined]) {
    assert.equal(layoutHasChatSidebar(mode), false);
  }
});

// A recorder for the setters a layout entry calls.
function setters() {
  const calls = {};
  const record = (name) => (value) => { calls[name] = value; };
  return {
    calls,
    deps: {
      setLayoutMode: record('layout'),
      setActiveSidebarTab: record('sidebar'),
      setIsChatVisible: record('chat'),
      setIsTerminalCollapsed: record('terminalCollapsed'),
      setActiveBottomTab: record('bottomTab'),
    },
  };
}

test('every layout the window renders can be entered', () => {
  assert.deepEqual([...LAYOUT_MODES].sort(), ['chat', 'chat-bottom', 'cli', 'ide', 'review', 'studio', 'study']);
  for (const mode of EDITOR_LAYOUTS) assert.ok(LAYOUT_MODES.includes(mode));
});

test('the studio opens with its four surfaces and the explorer retracted', () => {
  const { calls, deps } = setters();
  enterLayout('studio', deps);
  assert.deepEqual(calls, {
    layout: 'studio', sidebar: null, chat: true, terminalCollapsed: false, bottomTab: 'terminal',
  });
});

test('the study layout opens on the document with the chat beside it', () => {
  const { calls, deps } = setters();
  enterLayout('study', deps);
  assert.deepEqual(calls, { layout: 'study', sidebar: null, chat: true, terminalCollapsed: true });
});

test('the CLI layout opens on the terminal with the sidebar and chat retracted', () => {
  const { calls, deps } = setters();
  enterLayout('cli', deps);
  assert.deepEqual(calls, { layout: 'cli', sidebar: null, chat: false, bottomTab: 'terminal' });
});

test('the other layouts change only what they own', () => {
  const review = setters();
  enterLayout('review', review.deps);
  assert.deepEqual(review.calls, { layout: 'review', sidebar: null });

  for (const mode of ['ide', 'chat', 'chat-bottom']) {
    const plain = setters();
    enterLayout(mode, plain.deps);
    assert.deepEqual(plain.calls, { layout: mode });
  }
});
