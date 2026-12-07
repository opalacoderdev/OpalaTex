import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_TERMINAL_POSITION,
  TERMINAL_POSITION_STORAGE_KEY,
  ideArrangement,
  normalizeTerminalPosition,
  readTerminalPosition,
  resolveRightSlot,
  writeTerminalPosition,
} from '../ideArrangement.js';

const arrange = (editorVisible, terminalVisible, terminalPosition, chatVisible) => (
  ideArrangement({ editorVisible, terminalVisible, terminalPosition, chatVisible })
);

test('the default arrangement is the IDE: editor centre, terminal below, chat right', () => {
  assert.deepEqual(arrange(true, true, 'bottom', true), {
    editor: true, terminal: 'bottom', chat: 'right', empty: false,
  });
});

test('a collapsed terminal at the bottom keeps its place, as its tab strip', () => {
  assert.equal(arrange(true, false, 'bottom', false).terminal, 'bottom');
});

test('a hidden chat is placed nowhere', () => {
  assert.equal(arrange(true, true, 'bottom', false).chat, null);
  assert.equal(arrange(true, true, 'right', false).chat, null);
});

test('the terminal on the right takes the chat slot when the chat is hidden', () => {
  assert.deepEqual(arrange(true, true, 'right', false), {
    editor: true, terminal: 'right', chat: null, empty: false,
  });
});

test('on the right, a collapsed terminal is not on screen at all', () => {
  assert.deepEqual(arrange(true, false, 'right', false), {
    editor: true, terminal: null, chat: null, empty: false,
  });
});

test('the right slot has one occupant, and the chat wins when both are flagged', () => {
  assert.deepEqual(arrange(true, true, 'right', true), {
    editor: true, terminal: null, chat: 'right', empty: false,
  });
});

test('a hidden editor gives the centre to a visible bottom terminal, the chat staying right', () => {
  assert.deepEqual(arrange(false, true, 'bottom', true), {
    editor: false, terminal: 'center', chat: 'right', empty: false,
  });
});

test('a hidden editor with no terminal gives the centre to the chat', () => {
  assert.deepEqual(arrange(false, false, 'bottom', true), {
    editor: false, terminal: null, chat: 'center', empty: false,
  });
});

test('a hidden editor gives the centre to the right slot occupant', () => {
  assert.deepEqual(arrange(false, true, 'right', false), {
    editor: false, terminal: 'center', chat: null, empty: false,
  });
  assert.deepEqual(arrange(false, false, 'right', true), {
    editor: false, terminal: null, chat: 'center', empty: false,
  });
});

test('with everything hidden the centre is empty; a bottom terminal keeps its strip', () => {
  assert.deepEqual(arrange(false, false, 'bottom', false), {
    editor: false, terminal: 'bottom', chat: null, empty: true,
  });
  assert.deepEqual(arrange(false, false, 'right', false), {
    editor: false, terminal: null, chat: null, empty: true,
  });
});

test('an unknown terminal position is treated as the bottom', () => {
  assert.equal(normalizeTerminalPosition('left'), DEFAULT_TERMINAL_POSITION);
  assert.equal(normalizeTerminalPosition(undefined), 'bottom');
  assert.deepEqual(arrange(true, true, 'left', true), arrange(true, true, 'bottom', true));
});

const slot = (chatVisible, terminalVisible) => ({ chatVisible, terminalVisible });

test('with the terminal at the bottom the chat and terminal never exclude each other', () => {
  assert.equal(resolveRightSlot(slot(true, false), slot(true, true), 'bottom'), null);
  assert.equal(resolveRightSlot(slot(false, true), slot(true, true), 'bottom'), null);
});

test('showing the chat while the terminal holds the right slot collapses the terminal', () => {
  assert.deepEqual(resolveRightSlot(slot(false, true), slot(true, true), 'right'), { terminalVisible: false });
});

test('showing the terminal while the chat holds the right slot hides the chat', () => {
  assert.deepEqual(resolveRightSlot(slot(true, false), slot(true, true), 'right'), { chatVisible: false });
});

test('when both appear at once, or were already both flagged, the chat keeps the slot', () => {
  assert.deepEqual(resolveRightSlot(slot(false, false), slot(true, true), 'right'), { terminalVisible: false });
  assert.deepEqual(resolveRightSlot(slot(true, true), slot(true, true), 'right'), { terminalVisible: false });
});

test('one occupant or none needs no correction', () => {
  for (const next of [slot(true, false), slot(false, true), slot(false, false)]) {
    assert.equal(resolveRightSlot(slot(true, true), next, 'right'), null);
  }
});

const memoryStorage = (initial = {}) => {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    data,
  };
};

test('the terminal position is stored as a preference and read back', () => {
  const storage = memoryStorage();
  assert.equal(readTerminalPosition(storage), 'bottom');
  writeTerminalPosition('right', storage);
  assert.equal(storage.data.get(TERMINAL_POSITION_STORAGE_KEY), 'right');
  assert.equal(readTerminalPosition(storage), 'right');
});

test('a stored value that is not a position reads as the default', () => {
  assert.equal(readTerminalPosition(memoryStorage({ [TERMINAL_POSITION_STORAGE_KEY]: 'top' })), 'bottom');
});

test('unavailable storage reads as the default and writes without throwing', () => {
  const broken = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
  assert.equal(readTerminalPosition(broken), 'bottom');
  assert.doesNotThrow(() => writeTerminalPosition('right', broken));
});
