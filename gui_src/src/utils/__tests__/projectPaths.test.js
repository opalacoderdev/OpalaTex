import test from 'node:test';
import assert from 'node:assert/strict';
import { absoluteNodePath } from '../projectPaths.js';

test('joins a Windows project path with backslashes', () => {
  assert.equal(
    absoluteNodePath('C:\\Users\\me\\paper', 'figures\\plot.png'),
    'C:\\Users\\me\\paper\\figures\\plot.png',
  );
});

test('normalizes forward slashes in the relative path on Windows', () => {
  assert.equal(
    absoluteNodePath('C:\\Users\\me\\paper\\', 'sections/intro.tex'),
    'C:\\Users\\me\\paper\\sections\\intro.tex',
  );
});

test('joins a POSIX project path with forward slashes', () => {
  assert.equal(absoluteNodePath('/home/me/paper/', 'figures/plot.png'), '/home/me/paper/figures/plot.png');
  assert.equal(absoluteNodePath('/home/me/paper', 'main.tex'), '/home/me/paper/main.tex');
});

test('an empty relative path is the project root', () => {
  assert.equal(absoluteNodePath('/home/me/paper/', ''), '/home/me/paper');
  assert.equal(absoluteNodePath('C:\\paper', '.'), 'C:\\paper');
});

test('keeps the separator of a filesystem root', () => {
  assert.equal(absoluteNodePath('C:\\', 'main.tex'), 'C:\\main.tex');
  assert.equal(absoluteNodePath('C:', 'main.tex'), 'C:\\main.tex');
  assert.equal(absoluteNodePath('/', 'main.tex'), '/main.tex');
});

test('no project path gives no path', () => {
  assert.equal(absoluteNodePath('', 'main.tex'), '');
  assert.equal(absoluteNodePath(undefined, 'main.tex'), '');
});
