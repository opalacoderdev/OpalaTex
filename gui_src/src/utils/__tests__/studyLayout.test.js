import test from 'node:test';
import assert from 'node:assert/strict';

import { isStudyDocument, projectPdfFiles, shouldOfferStudyPicker, studyNeedsPdfPicker } from '../studyLayout.js';

test('a PDF or a LaTeX source is shown as it is', () => {
  for (const file of ['paper.pdf', 'docs/Book.PDF', 'main.tex', 'chapters/intro.ltx']) {
    assert.equal(isStudyDocument(file), true, file);
    assert.equal(studyNeedsPdfPicker(file), false, file);
  }
});

test('any other tab, or none, asks for a PDF', () => {
  for (const file of ['notes.md', 'refs.bib', 'script.py', 'figure.png', '', null, undefined]) {
    assert.equal(studyNeedsPdfPicker(file), true, String(file));
  }
});

test('the project PDFs are listed from the whole tree, sorted', () => {
  const tree = [
    { name: 'main.tex', path: 'main.tex', isDirectory: false },
    { name: 'refs', path: 'refs', isDirectory: true, children: [
      { name: 'b.pdf', path: 'refs/b.pdf', isDirectory: false },
      { name: 'deep', path: 'refs/deep', isDirectory: true, children: [
        { name: 'A.PDF', path: 'refs/deep/A.PDF', isDirectory: false },
      ] },
      { name: 'notes.txt', path: 'refs/notes.txt', isDirectory: false },
    ] },
    { name: 'main.pdf', path: 'main.pdf', isDirectory: false },
  ];
  assert.deepEqual(projectPdfFiles(tree).map((f) => f.path), ['main.pdf', 'refs/b.pdf', 'refs/deep/A.PDF']);
  assert.deepEqual(projectPdfFiles(null), []);
});

const switched = {
  layoutMode: 'study', projectPath: '/b', filesProjectPath: '/b', promptedProject: '/a', selectedFile: '',
};

test('switching projects in the study layout offers the picker once the new files are listed', () => {
  assert.equal(shouldOfferStudyPicker(switched), true);
  // The old project's tree is still the one listed.
  assert.equal(shouldOfferStudyPicker({ ...switched, filesProjectPath: '/a' }), false);
  // Already asked for this project.
  assert.equal(shouldOfferStudyPicker({ ...switched, promptedProject: '/b' }), false);
  // A PDF is already open.
  assert.equal(shouldOfferStudyPicker({ ...switched, selectedFile: 'paper.pdf' }), false);
  // Another layout, or no project.
  assert.equal(shouldOfferStudyPicker({ ...switched, layoutMode: 'ide' }), false);
  assert.equal(shouldOfferStudyPicker({ ...switched, projectPath: '' }), false);
});
