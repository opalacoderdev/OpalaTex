// The tips shown when the app starts (StartupTipsModal): one feature at a time
// that the interface does not show on its own. The text of each tip lives in
// the locale files (`startupTips.tips.<id>.title` / `.body`); this module only
// orders them and decides which one comes next.

// How to send feedback comes first, so a new installation opens on it.
export const STARTUP_TIP_IDS = [
  'feedback',
  'promptProfile',
  'promptProfileTradeoffs',
  'excerptActions',
  'editExcerptFromPdf',
  'presentPdf',
  'pdfAnnotations',
  'layoutPanels',
  'interfaceSize',
  'slashCommands',
  'instructions',
  'monitors',
  'reasoningEffort',
  'dictation',
  'tutorial',
];

// Interface preferences (utils/preferences.js). The window opens at startup
// unless the user unchecked "Show tips at startup"; the next launch starts at
// the tip after the last one shown.
export const SHOW_TIPS_PREF = 'startupTips.show';
export const NEXT_TIP_PREF = 'startupTips.next';

/** Whether the tips open at startup: on unless the user turned them off. */
export function startupTipsEnabled(stored) {
  return String(stored ?? 'true').trim().toLowerCase() !== 'false';
}

/** The tip a stored index points at, wrapped into the list. */
export function tipIndex(stored, count = STARTUP_TIP_IDS.length) {
  const value = Number.parseInt(String(stored ?? '0'), 10);
  if (!(count > 0) || !Number.isFinite(value)) return 0;
  return ((value % count) + count) % count;
}

/** The index *delta* steps from *index*, going round at either end. */
export function stepTip(index, delta, count = STARTUP_TIP_IDS.length) {
  return tipIndex(index + delta, count);
}
