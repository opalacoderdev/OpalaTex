// Editor groups: the split editor.
//
// The editor area holds one or two groups. Each group has its own tab list and
// its own active tab, so two documents can be on screen at once — two PDFs, a
// source file beside a reference PDF, the same file twice. Exactly one group is
// focused: it is the one the rest of the app means by "the open file" (saving,
// compiling, the inline prompt, what the agent is told it is looking at), so
// every existing single-file code path keeps working on the focused group.
//
// The state is a plain value and every function here is pure, so the rules —
// where a tab lands, what a closed group hands its focus to — are tested
// without the app:
//
//   { groups: [{ id, openFiles, activeFile }], focusedId, orientation, nextSeq }
//
// `orientation` is 'horizontal' (side by side) or 'vertical' (one above the
// other). Paths are compared with the `samePath` the caller passes, since the
// IDE compares them case-insensitively on some platforms.

export const MAX_EDITOR_GROUPS = 2;
export const SPLIT_ORIENTATIONS = ['horizontal', 'vertical'];

const defaultSamePath = (a, b) => a === b;

/**
 * The Monaco model path of a file in a group. Each group has models of its own,
 * so a file open in both panes is two models: Monaco disposes an editor's model
 * when the editor unmounts, which would otherwise pull the document out from
 * under the other pane, and one model's change events would reach both panes.
 */
export function editorModelPath(groupId, filePath) {
  return groupId ? `${groupId}/${filePath || ''}` : (filePath || '');
}

export function createEditorGroupsState() {
  return {
    groups: [{ id: 'g0', openFiles: [], activeFile: null }],
    focusedId: 'g0',
    orientation: 'horizontal',
    nextSeq: 1,
  };
}

export const isSplit = (state) => state.groups.length > 1;

export function focusedGroup(state) {
  return state.groups.find((group) => group.id === state.focusedId) || state.groups[0];
}

/** The group that is not focused, or null when the editor is not split. */
export function otherGroup(state) {
  if (!isSplit(state)) return null;
  return state.groups.find((group) => group.id !== focusedGroup(state).id) || null;
}

export function findGroup(state, id) {
  return state.groups.find((group) => group.id === id) || null;
}

/** Every open tab across the groups, without duplicates, in on-screen order. */
export function allOpenFiles(state, samePath = defaultSamePath) {
  const files = [];
  for (const group of state.groups) {
    for (const file of group.openFiles) {
      if (!files.some((known) => samePath(known, file))) files.push(file);
    }
  }
  return files;
}

/** The file each group shows, focused group first (one entry when not split). */
export function visibleFiles(state) {
  const focused = focusedGroup(state);
  return [focused, ...state.groups.filter((group) => group !== focused)]
    .map((group) => group.activeFile)
    .filter(Boolean);
}

const replaceGroup = (state, id, update) => ({
  ...state,
  groups: state.groups.map((group) => (group.id === id ? update(group) : group)),
});

const resolve = (valueOrUpdater, previous) => (
  typeof valueOrUpdater === 'function' ? valueOrUpdater(previous) : valueOrUpdater
);

/** `setOpenFiles` of the focused group (value or updater, like a state setter). */
export function setFocusedOpenFiles(state, valueOrUpdater) {
  const focused = focusedGroup(state);
  const next = resolve(valueOrUpdater, focused.openFiles);
  if (next === focused.openFiles) return state;
  return replaceGroup(state, focused.id, (group) => ({ ...group, openFiles: next }));
}

/** Make `filePath` a group's active tab, adding the tab when it is not open there. */
export function setGroupActiveFile(state, groupId, filePath, samePath = defaultSamePath) {
  const group = findGroup(state, groupId);
  if (!group) return state;
  const isOpen = group.openFiles.some((file) => samePath(file, filePath));
  if (isOpen && group.activeFile === filePath) return state;
  return replaceGroup(state, groupId, () => ({
    ...group,
    openFiles: isOpen ? group.openFiles : [...group.openFiles, filePath],
    activeFile: filePath,
  }));
}

/** `setSelectedFile` of the focused group (value or updater). */
export function setFocusedActiveFile(state, valueOrUpdater) {
  const focused = focusedGroup(state);
  const next = resolve(valueOrUpdater, focused.activeFile) ?? null;
  if (next === focused.activeFile) return state;
  return replaceGroup(state, focused.id, (group) => ({ ...group, activeFile: next }));
}

export function focusGroup(state, id) {
  if (state.focusedId === id || !findGroup(state, id)) return state;
  return { ...state, focusedId: id };
}

/**
 * Focus the group a file should open "to the side" in: the other group when the
 * editor is split, a new empty one when it is not. The caller then opens the
 * file the ordinary way, which lands it in the now-focused group.
 */
export function focusSideGroup(state) {
  const other = otherGroup(state);
  if (other) return focusGroup(state, other.id);
  if (state.groups.length >= MAX_EDITOR_GROUPS) return state;
  const id = `g${state.nextSeq}`;
  return {
    ...state,
    groups: [...state.groups, { id, openFiles: [], activeFile: null }],
    focusedId: id,
    nextSeq: state.nextSeq + 1,
  };
}

export function setOrientation(state, orientation) {
  if (!SPLIT_ORIENTATIONS.includes(orientation) || state.orientation === orientation) return state;
  return { ...state, orientation };
}

/**
 * Drop every group left without tabs while another still has some, so closing
 * the last tab of a pane closes the pane. The focus moves to a surviving group
 * when its own group is the one dropped. A lone group is never dropped: an
 * editor with nothing open is still an editor.
 */
export function pruneEmptyGroups(state) {
  if (!isSplit(state)) return state;
  const kept = state.groups.filter((group) => group.openFiles.length > 0);
  if (kept.length === state.groups.length) return state;
  const groups = kept.length ? kept : [state.groups.find((group) => group.id === state.focusedId) || state.groups[0]];
  const focusedId = groups.some((group) => group.id === state.focusedId) ? state.focusedId : groups[0].id;
  return { ...state, groups, focusedId };
}

/**
 * Close `filePath` in one group. A closed active tab hands the focus to the
 * last remaining tab, as the tab bar always has; a group left empty is closed.
 */
export function closeFileInGroup(state, groupId, filePath, samePath = defaultSamePath) {
  const group = findGroup(state, groupId);
  if (!group || !group.openFiles.some((file) => samePath(file, filePath))) return state;
  const openFiles = group.openFiles.filter((file) => !samePath(file, filePath));
  const activeFile = samePath(group.activeFile, filePath)
    ? (openFiles[openFiles.length - 1] || null)
    : group.activeFile;
  return pruneEmptyGroups(replaceGroup(state, groupId, () => ({ ...group, openFiles, activeFile })));
}

/** Close `filePath` wherever it is open (a file that went away, close_file). */
export function closeFileEverywhere(state, filePath, samePath = defaultSamePath) {
  return state.groups.reduce(
    (current, group) => closeFileInGroup(current, group.id, filePath, samePath),
    state,
  );
}

/** Keep only `filePath` in a group. */
export function closeOtherFilesInGroup(state, groupId, filePath, samePath = defaultSamePath) {
  const group = findGroup(state, groupId);
  if (!group) return state;
  const kept = group.openFiles.filter((file) => samePath(file, filePath));
  return replaceGroup(state, groupId, () => ({ ...group, openFiles: kept, activeFile: kept[0] || null }));
}

/** Close every tab of a group; a split editor closes the pane with them. */
export function closeAllFilesInGroup(state, groupId) {
  const group = findGroup(state, groupId);
  if (!group) return state;
  return pruneEmptyGroups(replaceGroup(state, groupId, () => ({ ...group, openFiles: [], activeFile: null })));
}

/**
 * Join the two panes back into one: the focused group keeps its tabs and active
 * file, and receives the other group's tabs after its own (none is lost, none
 * appears twice).
 */
export function joinGroups(state, samePath = defaultSamePath) {
  if (!isSplit(state)) return state;
  const focused = focusedGroup(state);
  const openFiles = allOpenFiles(
    { groups: [focused, ...state.groups.filter((group) => group !== focused)] },
    samePath,
  );
  return { ...state, groups: [{ ...focused, openFiles }], focusedId: focused.id };
}

/**
 * Apply a path rewrite (a rename or a move) to every group: `mapPath` returns
 * the new path of a file, or the file itself when it is not affected. Tabs that
 * end up naming the same file are merged.
 */
export function mapGroupFiles(state, mapPath, samePath = defaultSamePath) {
  let changed = false;
  const groups = state.groups.map((group) => {
    const mapped = group.openFiles.map(mapPath);
    const openFiles = mapped.filter((file, index) => mapped.findIndex((other) => samePath(other, file)) === index);
    const activeFile = group.activeFile ? mapPath(group.activeFile) : group.activeFile;
    const same = activeFile === group.activeFile
      && openFiles.length === group.openFiles.length
      && openFiles.every((file, index) => file === group.openFiles[index]);
    if (same) return group;
    changed = true;
    return { ...group, openFiles, activeFile };
  });
  return changed ? { ...state, groups } : state;
}

/**
 * Remove the files `isGone` matches (deleted files or directories) from every
 * group. A removed active tab hands the focus to the group's last remaining
 * tab, and a group left empty is closed.
 */
export function removeGroupFiles(state, isGone) {
  let changed = false;
  const groups = state.groups.map((group) => {
    const openFiles = group.openFiles.filter((file) => !isGone(file));
    const activeGone = Boolean(group.activeFile) && isGone(group.activeFile);
    if (openFiles.length === group.openFiles.length && !activeGone) return group;
    changed = true;
    return {
      ...group,
      openFiles,
      activeFile: activeGone ? (openFiles[openFiles.length - 1] || null) : group.activeFile,
    };
  });
  return changed ? pruneEmptyGroups({ ...state, groups }) : state;
}

/** The group a file should be revealed in: the focused one if it has it, else any group that has it. */
export function groupShowingFile(state, filePath, samePath = defaultSamePath) {
  const focused = focusedGroup(state);
  if (focused.openFiles.some((file) => samePath(file, filePath))) return focused;
  return state.groups.find((group) => group.openFiles.some((file) => samePath(file, filePath))) || null;
}

/** Fraction of the editor area the first pane takes, kept away from the edges so no pane vanishes. */
export function clampSplitRatio(ratio) {
  if (!Number.isFinite(ratio)) return 0.5;
  return Math.min(0.85, Math.max(0.15, ratio));
}
