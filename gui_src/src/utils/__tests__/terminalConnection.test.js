import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { TERMINAL_RECONNECT_NOTICE_DELAY_MS, terminalStateAfterError } from '../terminalConnection.js';

// EventSource.readyState values.
const CONNECTING = 0;
const OPEN = 1;
const CLOSED = 2;

test('a dropped stream the browser is retrying is reconnecting', () => {
  assert.equal(terminalStateAfterError(CONNECTING), 'reconnecting');
  assert.equal(terminalStateAfterError(OPEN), 'reconnecting');
});

test('a stream the browser gave up on is closed, and needs the user', () => {
  assert.equal(terminalStateAfterError(CLOSED), 'closed');
});

test('a short drop is not reported', () => {
  // The browser's own retry is about 3 s: a notice sooner would flash on
  // every standby resume that recovers by itself.
  assert.ok(TERMINAL_RECONNECT_NOTICE_DELAY_MS > 3000);
});

test('the terminal hook writes only the PTY output into the terminal', () => {
  // A notice printed into the terminal lands in the middle of whatever the
  // running program drew there -- it broke a full-screen CLI's status line
  // after every standby. The state is shown beside the terminal instead.
  const source = readFileSync(new URL('../../hooks/useTerminal.js', import.meta.url), 'utf8');
  const writes = source.match(/term\.write\([^)]*\)/g) || [];
  assert.deepEqual(writes, ['term.write(bytes)']);
  assert.ok(!source.includes('terminalConnectionLost'));
});
