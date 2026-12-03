// The PDF's outline (its bookmarks: chapters, sections, subsections), as the
// viewer's outline sidebar shows it.
//
// pdf.js gives the outline as a tree of `{ title, dest, url, items }`, where
// `dest` is either a named destination (a string to look up) or an explicit
// one, `[pageRef, { name: 'XYZ' | 'FitH' | ... }, ...args]`. The sidebar needs
// each entry's place up front — its page, and how far down that page it
// starts — to mark the section the reader is in, so the whole tree is resolved
// once when the document loads.

/**
 * The PDF y coordinate (origin at the bottom) an explicit destination points
 * at, or null when it names none (Fit, FitB, or a null argument, which means
 * "keep the current position").
 */
export function destinationTopPdf(dest) {
  if (!Array.isArray(dest)) return null;
  const kind = dest[1]?.name;
  let top = null;
  if (kind === 'XYZ') top = dest[3];
  else if (kind === 'FitH' || kind === 'FitBH') top = dest[2];
  else if (kind === 'FitR') top = dest[5];
  return typeof top === 'number' && Number.isFinite(top) ? top : null;
}

async function explicitDestination(pdfDocument, dest) {
  if (Array.isArray(dest)) return dest;
  if (typeof dest === 'string' && dest) {
    const resolved = await pdfDocument.getDestination(dest);
    return Array.isArray(resolved) ? resolved : null;
  }
  return null;
}

async function pageNumberOf(pdfDocument, explicit) {
  const ref = explicit?.[0];
  if (ref == null) return null;
  // Some producers write the page index itself instead of a reference.
  if (Number.isInteger(ref)) return ref + 1;
  if (typeof ref === 'object') {
    const index = await pdfDocument.getPageIndex(ref);
    return Number.isInteger(index) ? index + 1 : null;
  }
  return null;
}

/**
 * How far down its page (0 = top, 1 = bottom) an explicit destination points,
 * through the page's viewport, which accounts for its rotation and crop box;
 * null when the destination names no height.
 */
export function destinationTopFraction(viewport, dest) {
  const top = destinationTopPdf(dest);
  if (top == null || !viewport || !(viewport.height > 0)) return null;
  const [, y] = viewport.convertToViewportPoint(0, top);
  if (!Number.isFinite(y)) return null;
  return Math.min(1, Math.max(0, y / viewport.height));
}

/**
 * Resolve the document's outline into
 * `[{ id, title, pageNumber, topFraction, dest, url, depth, children }]`,
 * `id` being the entry's position in the tree ("0", "0.2", ...) and
 * `topFraction` how far down its page it starts (`destinationTopFraction`).
 * An entry whose destination cannot be resolved keeps a null `pageNumber` and
 * is shown, not clickable, rather than dropped with its children. Returns `[]`
 * for a PDF without one.
 */
export async function resolvePdfOutline(pdfDocument) {
  const raw = await pdfDocument.getOutline();
  if (!Array.isArray(raw) || raw.length === 0) return [];

  // One viewport per page, however many entries start on it.
  const viewports = new Map();
  const viewportOf = (pageNumber) => {
    if (!viewports.has(pageNumber)) {
      viewports.set(pageNumber, pdfDocument.getPage(pageNumber).then((page) => page.getViewport({ scale: 1 })));
    }
    return viewports.get(pageNumber);
  };

  const resolveItems = (items, parentId, depth) => Promise.all((items || []).map(async (item, index) => {
    const id = parentId === '' ? String(index) : `${parentId}.${index}`;
    let dest = null;
    let pageNumber = null;
    let topFraction = null;
    try {
      dest = await explicitDestination(pdfDocument, item.dest);
      pageNumber = await pageNumberOf(pdfDocument, dest);
    } catch {
      dest = null;
      pageNumber = null;
    }
    if (pageNumber != null && destinationTopPdf(dest) != null) {
      try {
        topFraction = destinationTopFraction(await viewportOf(pageNumber), dest);
      } catch {
        topFraction = null;
      }
    }
    return {
      id,
      title: String(item.title || '').replace(/\s+/g, ' ').trim(),
      pageNumber,
      topFraction,
      dest,
      url: item.url || null,
      depth,
      children: await resolveItems(item.items, id, depth + 1),
    };
  }));

  return resolveItems(raw, '', 0);
}

/** The entries in reading order, children right after their parent. */
export function flattenOutline(nodes) {
  const out = [];
  const walk = (list) => {
    for (const node of list || []) {
      out.push(node);
      walk(node.children);
    }
  };
  walk(nodes);
  return out;
}

/**
 * The entry the reader is in: the last one, in reading order, that starts at
 * or above the reading position `{ page, offset, atEnd }` (`offset` being how
 * far down that page the reading line is, 0..1, and `atEnd` whether the view
 * is scrolled to the bottom). An entry with no known height starts at the top
 * of its page.
 *
 * A heading near the end of the last page can never reach the reading line,
 * since the view cannot scroll that far, so an entry the reader jumped to by
 * clicking it is the active one while the view is held at the bottom on its
 * page.
 */
export function activeOutlineId(flat, position, clickedId = null) {
  if (!position) return null;
  let activeIndex = -1;
  flat.forEach((node, index) => {
    if (node.pageNumber == null) return;
    const startsAbove = node.pageNumber < position.page
      || (node.pageNumber === position.page && (node.topFraction ?? 0) <= position.offset);
    if (startsAbove) activeIndex = index;
  });
  if (clickedId && position.atEnd) {
    const clickedIndex = flat.findIndex((node) => node.id === clickedId);
    if (clickedIndex > activeIndex && flat[clickedIndex]?.pageNumber === position.page) return clickedId;
  }
  return activeIndex >= 0 ? flat[activeIndex].id : null;
}

/** The ids of an entry's ancestors, outermost first ("0.2.1" → ["0", "0.2"]). */
export function outlineAncestorIds(id) {
  if (!id) return [];
  const parts = String(id).split('.');
  return parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join('.'));
}

/** The ids expanded when an outline first appears: the top-level entries. */
export function initiallyExpandedIds(nodes) {
  return new Set((nodes || []).filter((node) => node.children?.length).map((node) => node.id));
}
