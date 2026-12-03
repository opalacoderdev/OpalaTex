import React, { useEffect, useMemo, useRef, useState } from 'react';
import { FileText, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

// Asks which of the project's PDFs the study layout opens, when the open tab
// is not one it can show (utils/studyLayout.js). Closing it leaves the layout
// as it is; the user can still open a PDF from the explorer.
export default function StudyPdfPickerModal({ pdfFiles, onPick, onClose }) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState('');
  const [highlighted, setHighlighted] = useState(0);
  const listRef = useRef(null);

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return needle ? pdfFiles.filter((f) => String(f.path).toLowerCase().includes(needle)) : pdfFiles;
  }, [pdfFiles, filter]);

  useEffect(() => { setHighlighted(0); }, [filter]);

  useEffect(() => {
    const row = listRef.current?.querySelector(`[data-index="${highlighted}"]`);
    if (row) row.scrollIntoView({ block: 'nearest' });
  }, [highlighted]);

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHighlighted((i) => Math.min(i + 1, Math.max(0, shown.length - 1)));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHighlighted((i) => Math.max(0, i - 1));
    } else if (e.key === 'Enter' && shown[highlighted]) {
      e.preventDefault();
      onPick(shown[highlighted].path);
    }
  };

  return (
    <div className="vscode-modal-overlay" role="presentation" onMouseDown={onClose}>
      <div
        className="vscode-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="study-pdf-picker-title"
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onKeyDown}
        style={{ maxWidth: '560px', width: '90%' }}
      >
        <div className="vscode-modal-header">
          <span id="study-pdf-picker-title" className="vscode-sidebar-title" style={{ color: 'var(--vscode-text-fg)' }}>
            {t('studyPdfPicker.title', 'Open a PDF to study')}
          </span>
          <button type="button" className="vscode-bottom-panel-clear-btn" onClick={onClose} aria-label={t('studyPdfPicker.close', 'Close')}>
            <X size={14} />
          </button>
        </div>
        <div className="vscode-modal-content" style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {pdfFiles.length === 0 ? (
            <p style={{ margin: 0, fontSize: '13px', lineHeight: 1.5 }}>
              {t('studyPdfPicker.none', 'This project has no PDF files. Add one to the project, or compile a LaTeX document, and open it from the explorer.')}
            </p>
          ) : (
            <>
              <input
                type="text"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder={t('studyPdfPicker.filter', 'Filter by name')}
                aria-label={t('studyPdfPicker.filter', 'Filter by name')}
                autoFocus
              />
              <ul
                ref={listRef}
                role="listbox"
                aria-labelledby="study-pdf-picker-title"
                style={{ listStyle: 'none', margin: 0, padding: 0, maxHeight: '320px', overflowY: 'auto' }}
              >
                {shown.map((file, index) => (
                  <li
                    key={file.path}
                    data-index={index}
                    role="option"
                    aria-selected={index === highlighted}
                    onMouseEnter={() => setHighlighted(index)}
                    onClick={() => onPick(file.path)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '8px',
                      padding: '6px 8px',
                      borderRadius: '4px',
                      cursor: 'pointer',
                      background: index === highlighted ? 'var(--vscode-hover-item)' : 'transparent',
                    }}
                  >
                    <FileText size={15} style={{ flex: '0 0 auto', color: 'var(--vscode-descriptionForeground)' }} />
                    <span style={{ fontSize: '13px' }}>{file.name}</span>
                    {file.path !== file.name && (
                      <span style={{ fontSize: '11px', color: 'var(--vscode-descriptionForeground)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {file.path}
                      </span>
                    )}
                  </li>
                ))}
                {shown.length === 0 && (
                  <li style={{ padding: '6px 8px', fontSize: '12px', color: 'var(--vscode-descriptionForeground)' }}>
                    {t('studyPdfPicker.noMatch', 'No PDF matches the filter.')}
                  </li>
                )}
              </ul>
            </>
          )}
        </div>
        <div className="vscode-modal-footer">
          <button type="button" className="vscode-button-secondary" onClick={onClose} autoFocus={pdfFiles.length === 0}>
            {t('studyPdfPicker.cancel', 'Cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
