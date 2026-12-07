// The integrated terminal's link to its PTY on the backend is an EventSource
// (`/api/terminal/stream`). Its state is shown beside the terminal, never
// written into it: the terminal's screen belongs to the program running there,
// and a line printed into it lands in the middle of that program's own drawing
// (a full-screen CLI's status line, an editor). The PTY itself lives on the
// backend and survives a dropped stream; the browser reconnects on its own and
// the backend replays what was missed (`Last-Event-ID`), so most drops -- the
// system entering standby aborts every open request of the embedded browser --
// need no action from the user at all.

/** EventSource.CLOSED, spelled out so this module also runs under node. */
const EVENT_SOURCE_CLOSED = 2;

/**
 * A drop shorter than this is not reported: the browser's own retry (about
 * 3 s by default, sooner on resume) usually restores the stream first.
 */
export const TERMINAL_RECONNECT_NOTICE_DELAY_MS = 4000;

/**
 * The state an EventSource error leaves the terminal in.
 *
 * The browser retries by itself unless the source is closed -- which it does
 * after an HTTP error status, when retrying cannot help -- so `closed` is the
 * only state that needs the user.
 *
 * @param {number} readyState the EventSource's readyState after the error
 * @returns {'reconnecting' | 'closed'}
 */
export function terminalStateAfterError(readyState) {
  return readyState === EVENT_SOURCE_CLOSED ? 'closed' : 'reconnecting';
}
