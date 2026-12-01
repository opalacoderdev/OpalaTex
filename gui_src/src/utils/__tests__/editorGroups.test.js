import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_EDITOR_GROUPS,
  allOpenFiles,
  clampSplitRatio,
  closeAllFilesInGroup,
  closeFileEverywhere,
  closeFileInGroup,
  closeOtherFilesInGroup,
  createEditorGroupsState,
  focusGroup,
  focusSideGroup,
  focusedGroup,
  groupShowingFile,
  isSplit,
  joinGroups,
  mapGroupFiles,
  otherGroup,
  removeGroupFiles,
  setFocusedActiveFile,
  setFocusedOpenFiles,
  setOrientation,
  visibleFiles,
} from '../editorGroups.js';

const caseInsensitive = (a, b) => String(a || '').toLowerCase() === String(b || '').toLowerCase();

// One group with a.tex (active) and b.pdf, split with c.pdf on the side (focused).
const splitState = () => {
  let state = createEditorGroupsState();
  state = setFocusedOpenFiles(state, ['a.tex', 'b.pdf']);
  state = setFocusedActiveFile(state, 'a.tex');
  state = focusSideGroup(state);
  state = setFocusedOpenFiles(state, (prev) => [...prev, 'c.pdf']);
  state = setFocusedActiveFile(state, 'c.pdf');
  return state;
};

test('starts as a single empty group that is focused', () => {
  const state = createEditorGroupsState();
  assert.equal(state.groups.length, 1);
  assert.equal(isSplit(state), false);
  assert.equal(focusedGroup(state).activeFile, null);
  assert.equal(otherGroup(state), null);
  assert.equal(state.orientation, 'horizontal');
});

test('the focused-group setters behave like state setters and leave other groups alone', () => {
  const state = splitState();
  const [left, right] = state.groups;
  assert.deepEqual(left.openFiles, ['a.tex', 'b.pdf']);
  assert.equal(left.activeFile, 'a.tex');
  assert.deepEqual(right.openFiles, ['c.pdf']);
  assert.equal(right.activeFile, 'c.pdf');
  assert.equal(state.focusedId, right.id);
  // A setter that changes nothing returns the same state object.
  assert.equal(setFocusedActiveFile(state, 'c.pdf'), state);
  assert.equal(setFocusedOpenFiles(state, (prev) => prev), state);
});

test('opening to the side creates at most one extra group, then reuses it', () => {
  let state = splitState();
  assert.equal(state.groups.length, MAX_EDITOR_GROUPS);
  const right = state.focusedId;
  state = focusSideGroup(state);
  assert.equal(state.groups.length, MAX_EDITOR_GROUPS);
  assert.notEqual(state.focusedId, right, 'the side of the right pane is the left pane');
  state = focusSideGroup(state);
  assert.equal(state.focusedId, right);
});

test('group ids are never reused, so a pane that survives a close keeps its identity', () => {
  let state = splitState();
  const firstIds = state.groups.map((group) => group.id);
  state = closeAllFilesInGroup(state, firstIds[0]);
  state = focusSideGroup(state);
  const ids = state.groups.map((group) => group.id);
  assert.equal(new Set(ids).size, 2);
  assert.ok(!firstIds.includes(ids[1]));
});

test('lists every open file once, in on-screen order, and the visible files focused first', () => {
  let state = splitState();
  state = setFocusedOpenFiles(state, (prev) => [...prev, 'A.TEX']);
  assert.deepEqual(allOpenFiles(state, caseInsensitive), ['a.tex', 'b.pdf', 'c.pdf']);
  assert.deepEqual(visibleFiles(state), ['c.pdf', 'a.tex']);
});

test('closing a non-active tab keeps the active one; closing the active one picks the last tab', () => {
  let state = splitState();
  const left = state.groups[0].id;
  state = closeFileInGroup(state, left, 'b.pdf');
  assert.equal(state.groups[0].activeFile, 'a.tex');
  state = setFocusedOpenFiles(splitState(), (prev) => prev);
  state = closeFileInGroup(state, left, 'a.tex');
  assert.equal(state.groups[0].activeFile, 'b.pdf');
});

test('closing the last tab of a pane closes the pane and moves the focus to the survivor', () => {
  let state = splitState();
  const [left, right] = state.groups.map((group) => group.id);
  state = closeFileInGroup(state, right, 'c.pdf');
  assert.equal(isSplit(state), false);
  assert.equal(state.focusedId, left);
  assert.equal(focusedGroup(state).activeFile, 'a.tex');
});

test('the last group stays even with no tabs', () => {
  let state = createEditorGroupsState();
  state = setFocusedOpenFiles(state, ['x.md']);
  state = setFocusedActiveFile(state, 'x.md');
  state = closeFileInGroup(state, state.focusedId, 'x.md');
  assert.equal(state.groups.length, 1);
  assert.equal(focusedGroup(state).activeFile, null);
});

test('the same file can be open in both panes, and close_file closes it in both', () => {
  let state = splitState();
  state = setFocusedOpenFiles(state, (prev) => [...prev, 'a.tex']);
  state = setFocusedActiveFile(state, 'a.tex');
  assert.deepEqual(visibleFiles(state), ['a.tex', 'a.tex']);
  state = closeFileEverywhere(state, 'A.tex', caseInsensitive);
  assert.equal(isSplit(state), true);
  assert.deepEqual(state.groups[0].openFiles, ['b.pdf']);
  assert.deepEqual(state.groups[1].openFiles, ['c.pdf']);
});

test('close others keeps one tab; close all in a split closes that pane', () => {
  let state = splitState();
  const [left, right] = state.groups.map((group) => group.id);
  state = closeOtherFilesInGroup(state, left, 'b.pdf');
  assert.deepEqual(state.groups[0].openFiles, ['b.pdf']);
  assert.equal(state.groups[0].activeFile, 'b.pdf');
  state = closeAllFilesInGroup(state, left);
  assert.equal(isSplit(state), false);
  assert.equal(state.focusedId, right);
});

test('joining the panes keeps the focused pane and appends the other tabs without duplicates', () => {
  let state = splitState();
  state = setFocusedOpenFiles(state, (prev) => [...prev, 'a.tex']);
  state = joinGroups(state);
  assert.equal(isSplit(state), false);
  assert.deepEqual(focusedGroup(state).openFiles, ['c.pdf', 'a.tex', 'b.pdf']);
  assert.equal(focusedGroup(state).activeFile, 'c.pdf');
});

test('renames and moves rewrite the tabs and the active file of every pane', () => {
  let state = splitState();
  state = mapGroupFiles(state, (file) => (file === 'a.tex' ? 'ch/a.tex' : file));
  assert.deepEqual(state.groups[0].openFiles, ['ch/a.tex', 'b.pdf']);
  assert.equal(state.groups[0].activeFile, 'ch/a.tex');
  const unchanged = mapGroupFiles(state, (file) => file);
  assert.equal(unchanged, state);
  // A rename onto a name already open merges the two tabs.
  state = mapGroupFiles(state, (file) => (file === 'b.pdf' ? 'ch/a.tex' : file));
  assert.deepEqual(state.groups[0].openFiles, ['ch/a.tex']);
});

test('deleted files leave every pane, and a pane left empty closes', () => {
  let state = splitState();
  state = removeGroupFiles(state, (file) => file.endsWith('.pdf'));
  assert.equal(isSplit(state), false);
  assert.deepEqual(focusedGroup(state).openFiles, ['a.tex']);
  assert.equal(focusedGroup(state).activeFile, 'a.tex');
  assert.equal(removeGroupFiles(state, () => false), state);
});

test('a file is revealed in the focused pane when it is there, else in the pane that has it', () => {
  const state = splitState();
  const [left, right] = state.groups.map((group) => group.id);
  assert.equal(groupShowingFile(state, 'c.pdf').id, right);
  assert.equal(groupShowingFile(state, 'a.tex').id, left);
  assert.equal(groupShowingFile(state, 'zzz.md'), null);
  assert.equal(groupShowingFile(focusGroup(state, left), 'a.tex').id, left);
});

test('orientation accepts only the two known values', () => {
  const state = splitState();
  assert.equal(setOrientation(state, 'vertical').orientation, 'vertical');
  assert.equal(setOrientation(state, 'diagonal'), state);
});

test('the split ratio never lets a pane vanish', () => {
  assert.equal(clampSplitRatio(0), 0.15);
  assert.equal(clampSplitRatio(1), 0.85);
  assert.equal(clampSplitRatio(0.4), 0.4);
  assert.equal(clampSplitRatio(Number.NaN), 0.5);
});
