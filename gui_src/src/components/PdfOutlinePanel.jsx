import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { activeOutlineId, flattenOutline, initiallyExpandedIds, outlineAncestorIds } from '../utils/pdfOutline';

// The PDF viewer's outline sidebar: the document's bookmarks (chapters,
// sections, subsections) as a collapsible tree, the entry the reader is in
// marked and kept in view. `outline` is `resolvePdfOutline`'s tree and
// `readingPosition` where the reader is (`activeOutlineId`).
export default function PdfOutlinePanel({ outline, readingPosition, onNavigate, onClose }) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(() => initiallyExpandedIds(outline));
  const [clickedId, setClickedId] = useState(null);
  const listRef = useRef(null);

  const flat = useMemo(() => flattenOutline(outline), [outline]);

  // A different tree has ids that mean other entries, so what was expanded no
  // longer applies. A recompile that leaves the headings as they were resolves
  // an equal tree, and keeps the reader's expansion.
  const signature = useMemo(() => flat.map((node) => `${node.id}\u0000${node.title}`).join('\u0001'), [flat]);
  const lastSignatureRef = useRef(signature);
  useEffect(() => {
    if (lastSignatureRef.current === signature) return;
    lastSignatureRef.current = signature;
    setExpanded(initiallyExpandedIds(outline));
    setClickedId(null);
  }, [signature, outline]);
  const activeId = activeOutlineId(flat, readingPosition, clickedId);

  // Reading into a collapsed section opens the path to it, as readers do.
  useEffect(() => {
    if (!activeId) return;
    const ancestors = outlineAncestorIds(activeId);
    setExpanded((prev) => (ancestors.every((id) => prev.has(id)) ? prev : new Set([...prev, ...ancestors])));
  }, [activeId]);

  useEffect(() => {
    if (!activeId || !listRef.current) return;
    const row = listRef.current.querySelector(`[data-outline-id="${activeId}"]`);
    if (row) row.scrollIntoView({ block: 'nearest' });
  }, [activeId, expanded]);

  const toggle = (id) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderNodes = (nodes) => nodes.map((node) => {
    const hasChildren = node.children.length > 0;
    const isOpen = expanded.has(node.id);
    const isActive = node.id === activeId;
    const canNavigate = node.pageNumber != null;
    return (
      <li key={node.id} role="treeitem" aria-expanded={hasChildren ? isOpen : undefined} aria-selected={isActive}>
        <div
          className={`pdf-outline-row${isActive ? ' is-active' : ''}${canNavigate ? '' : ' is-disabled'}`}
          data-outline-id={node.id}
          style={{ paddingLeft: `${6 + node.depth * 14}px` }}
        >
          {hasChildren ? (
            <button
              type="button"
              className="pdf-outline-twisty"
              onClick={() => toggle(node.id)}
              aria-label={isOpen ? t('pdfPreview.outlineCollapse', 'Collapse') : t('pdfPreview.outlineExpand', 'Expand')}
            >
              {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
          ) : (
            <span className="pdf-outline-twisty" aria-hidden="true" />
          )}
          <button
            type="button"
            className="pdf-outline-title"
            disabled={!canNavigate}
            onClick={() => {
              setClickedId(node.id);
              onNavigate(node);
            }}
            title={node.title}
          >
            <span className="pdf-outline-text">{node.title || t('pdfPreview.outlineUntitled', '(untitled)')}</span>
            {canNavigate && <span className="pdf-outline-page">{node.pageNumber}</span>}
          </button>
        </div>
        {hasChildren && isOpen && <ul role="group">{renderNodes(node.children)}</ul>}
      </li>
    );
  });

  return (
    <aside className="pdf-outline-panel" aria-label={t('pdfPreview.outlineTitle', 'Outline')}>
      <div className="pdf-outline-header">
        <span>{t('pdfPreview.outlineTitle', 'Outline')}</span>
        <button
          type="button"
          className="vscode-bottom-panel-clear-btn"
          onClick={onClose}
          title={t('pdfPreview.outlineHide', 'Hide outline')}
          aria-label={t('pdfPreview.outlineHide', 'Hide outline')}
        >
          <X size={14} />
        </button>
      </div>
      <div className="pdf-outline-list" ref={listRef}>
        {outline.length === 0 ? (
          <p className="pdf-outline-empty">{t('pdfPreview.outlineEmpty', 'This PDF has no outline.')}</p>
        ) : (
          <ul role="tree">{renderNodes(outline)}</ul>
        )}
      </div>
    </aside>
  );
}
