import test from 'node:test';
import assert from 'node:assert/strict';

import {
  activeOutlineId,
  destinationTopFraction,
  destinationTopPdf,
  flattenOutline,
  initiallyExpandedIds,
  outlineAncestorIds,
  resolvePdfOutline,
} from '../pdfOutline.js';

// A stand-in for a pdf.js page viewport: an unrotated 800pt-high page, whose
// PDF y axis points up and whose viewport y axis points down.
const fakeViewport = { height: 800, convertToViewportPoint: (x, y) => [x, 800 - y] };

// A stand-in for a pdf.js document: page references are `{ num }` objects
// whose page index is `num - 10`, and named destinations come from `named`.
function fakeDocument(outline, named = {}) {
  const pagesRead = [];
  return {
    pagesRead,
    getPage: async (n) => {
      pagesRead.push(n);
      return { getViewport: () => fakeViewport };
    },
    getOutline: async () => outline,
    getDestination: async (name) => named[name] ?? null,
    getPageIndex: async (ref) => {
      if (ref.num === 999) throw new Error('Invalid page reference');
      return ref.num - 10;
    },
  };
}

const xyz = (num, top) => [{ num, gen: 0 }, { name: 'XYZ' }, 72, top, null];

test('a PDF without an outline resolves to an empty list', async () => {
  assert.deepEqual(await resolvePdfOutline(fakeDocument(null)), []);
  assert.deepEqual(await resolvePdfOutline(fakeDocument([])), []);
});

test('explicit and named destinations both resolve to their page, recursively', async () => {
  const outline = [
    {
      title: 'Introduction',
      dest: xyz(10, 700),
      items: [
        { title: 'Motivation', dest: 'sec.motivation', items: [] },
      ],
    },
    { title: '  Results\n and   discussion ', dest: xyz(14, 500), items: [] },
  ];
  const doc = fakeDocument(outline, { 'sec.motivation': xyz(11, 300) });
  const nodes = await resolvePdfOutline(doc);

  assert.equal(nodes.length, 2);
  assert.equal(nodes[0].id, '0');
  assert.equal(nodes[0].pageNumber, 1);
  assert.equal(nodes[0].depth, 0);
  assert.equal(nodes[0].children[0].id, '0.0');
  assert.equal(nodes[0].children[0].pageNumber, 2);
  assert.equal(nodes[0].children[0].depth, 1);
  assert.deepEqual(nodes[0].children[0].dest, xyz(11, 300));
  assert.equal(nodes[1].id, '1');
  assert.equal(nodes[1].pageNumber, 5);
  assert.equal(nodes[1].title, 'Results and discussion');
  assert.equal(nodes[0].topFraction, 100 / 800);
  assert.equal(nodes[0].children[0].topFraction, 500 / 800);
});

test('each page is read once, however many entries start on it', async () => {
  const doc = fakeDocument([
    { title: 'A', dest: xyz(10, 700), items: [] },
    { title: 'B', dest: xyz(10, 400), items: [] },
    { title: 'C', dest: xyz(11, 700), items: [] },
    { title: 'D', dest: [{ num: 12 }, { name: 'Fit' }], items: [] },
  ]);
  const nodes = await resolvePdfOutline(doc);
  assert.deepEqual(doc.pagesRead.sort(), [1, 2]);
  assert.equal(nodes[3].topFraction, null);
});

test('a page given as an index instead of a reference is accepted', async () => {
  const nodes = await resolvePdfOutline(fakeDocument([
    { title: 'Appendix', dest: [6, { name: 'Fit' }], items: [] },
  ]));
  assert.equal(nodes[0].pageNumber, 7);
});

test('an entry that cannot be resolved is kept, without a page, with its children', async () => {
  const nodes = await resolvePdfOutline(fakeDocument([
    {
      title: 'Broken',
      dest: xyz(999, 10),
      items: [{ title: 'Child', dest: xyz(12, 10), items: [] }],
    },
    { title: 'Missing name', dest: 'nowhere', items: [] },
    { title: 'Link', dest: null, url: 'https://example.org', items: [] },
  ]));
  assert.equal(nodes[0].pageNumber, null);
  assert.equal(nodes[0].children[0].pageNumber, 3);
  assert.equal(nodes[1].pageNumber, null);
  assert.equal(nodes[2].pageNumber, null);
  assert.equal(nodes[2].url, 'https://example.org');
});

test('the top a destination points at depends on its kind', () => {
  assert.equal(destinationTopPdf(xyz(10, 640)), 640);
  assert.equal(destinationTopPdf([{}, { name: 'FitH' }, 500]), 500);
  assert.equal(destinationTopPdf([{}, { name: 'FitBH' }, 420]), 420);
  assert.equal(destinationTopPdf([{}, { name: 'FitR' }, 0, 100, 300, 400]), 400);
  assert.equal(destinationTopPdf([{}, { name: 'Fit' }]), null);
  assert.equal(destinationTopPdf([{}, { name: 'XYZ' }, null, null, null]), null);
  assert.equal(destinationTopPdf(null), null);
});

test('the top becomes a fraction of the page, clamped to it', () => {
  assert.equal(destinationTopFraction(fakeViewport, xyz(10, 600)), 0.25);
  assert.equal(destinationTopFraction(fakeViewport, xyz(10, 900)), 0);
  assert.equal(destinationTopFraction(fakeViewport, xyz(10, -50)), 1);
  assert.equal(destinationTopFraction(fakeViewport, [{}, { name: 'Fit' }]), null);
  assert.equal(destinationTopFraction(null, xyz(10, 600)), null);
});

const tree = [
  { id: '0', pageNumber: 1, topFraction: 0.1, children: [
    { id: '0.0', pageNumber: 2, topFraction: 0.2, children: [] },
    { id: '0.1', pageNumber: 2, topFraction: 0.7, children: [
      { id: '0.1.0', pageNumber: 3, topFraction: null, children: [] },
    ] },
  ] },
  { id: '1', pageNumber: null, topFraction: null, children: [] },
  { id: '2', pageNumber: 6, topFraction: 0.95, children: [] },
];
const at = (page, offset) => ({ page, offset });

test('the outline flattens in reading order', () => {
  assert.deepEqual(flattenOutline(tree).map((n) => n.id), ['0', '0.0', '0.1', '0.1.0', '1', '2']);
});

test('the active entry is the last one starting above the reading position', () => {
  const flat = flattenOutline(tree);
  assert.equal(activeOutlineId(flat, at(1, 0)), null);
  assert.equal(activeOutlineId(flat, at(1, 0.5)), '0');
  assert.equal(activeOutlineId(flat, at(2, 0.1)), '0');
  assert.equal(activeOutlineId(flat, at(2, 0.3)), '0.0');
  assert.equal(activeOutlineId(flat, at(2, 0.8)), '0.1');
  // No known height: it starts at the top of its page.
  assert.equal(activeOutlineId(flat, at(3, 0)), '0.1.0');
  assert.equal(activeOutlineId(flat, at(6, 0.5)), '0.1.0');
  assert.equal(activeOutlineId(flat, null), null);
});

test('a clicked entry the view cannot scroll up to is active at the bottom', () => {
  const flat = flattenOutline(tree);
  const atEnd = (page, offset) => ({ page, offset, atEnd: true });
  // The last page's heading sits too low to reach the reading line.
  assert.equal(activeOutlineId(flat, atEnd(6, 0.6), '2'), '2');
  assert.equal(activeOutlineId(flat, atEnd(5, 0.9), '2'), '0.1.0');
  // Away from the bottom the reading line decides, clicked or not.
  assert.equal(activeOutlineId(flat, at(6, 0.6), '2'), '0.1.0');
  assert.equal(activeOutlineId(flat, at(2, 0.3), '0.1'), '0.0');
  // A clicked entry the reader has read past does not take the mark back.
  assert.equal(activeOutlineId(flat, atEnd(2, 0.8), '0.0'), '0.1');
});

test('ancestors and the initially expanded entries', () => {
  assert.deepEqual(outlineAncestorIds('0.1.0'), ['0', '0.1']);
  assert.deepEqual(outlineAncestorIds('2'), []);
  assert.deepEqual([...initiallyExpandedIds(tree)], ['0']);
});
