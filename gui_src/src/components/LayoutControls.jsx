import React, { useEffect, useRef, useState } from 'react';
import { Check, ChevronUp, PanelBottom, PanelLeft, PanelRight, PanelTop, SquareTerminal } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { LAYOUT_MODES, layoutPanels } from '../utils/layoutModes';

// The window's arrangement controls, at the right end of the status bar:
//
//   [diagram  Layout name  ^]  [left] [editor] [bottom] [right]
//
// The first opens the layout selector; the other four show and hide the
// workspace sidebar, the editor, the terminal and the chat inside the current
// layout. The terminal's icon follows where it sits: under the editor, or on
// the right in the chat's slot (utils/ideArrangement.js). What
// each panel can do in each layout is `layoutPanels` (utils/layoutModes.js): a
// toggle the layout cannot honour is rendered disabled, with the reason as its
// tooltip, rather than left clickable and inert.

// A schematic of each layout, drawn in a 24x16 box: the parts the layout puts
// on screen, filled where the layout's main surface is.
const DIAGRAMS = {
  ide: (
    <>
      <rect x="1" y="1" width="5" height="14" />
      <rect x="7" y="1" width="10" height="9" className="is-main" />
      <rect x="7" y="11" width="10" height="4" />
      <rect x="18" y="1" width="5" height="14" />
    </>
  ),
  studio: (
    <>
      <rect x="1" y="1" width="11" height="8" className="is-main" />
      <rect x="12" y="1" width="11" height="8" className="is-main" />
      <rect x="1" y="10" width="11" height="5" />
      <rect x="12" y="10" width="11" height="5" />
    </>
  ),
  study: (
    <>
      <rect x="1" y="1" width="4" height="14" />
      <rect x="6" y="1" width="11" height="14" className="is-main" />
      <path d="M8 4 H15 M8 6.5 H15 M8 9 H15 M8 11.5 H13" className="is-glyph" />
      <rect x="18" y="1" width="5" height="14" />
    </>
  ),
  cli: (
    <>
      <rect x="1" y="1" width="22" height="14" className="is-main" />
      <path d="M5 6 L8 8 L5 10 M10 11 H14" className="is-glyph" />
    </>
  ),
  chat: (
    <>
      <rect x="1" y="1" width="6" height="14" />
      <rect x="8" y="1" width="15" height="14" className="is-main" />
    </>
  ),
  'chat-bottom': (
    <>
      <rect x="1" y="1" width="6" height="14" />
      <rect x="8" y="1" width="15" height="9" className="is-main" />
      <rect x="8" y="11" width="15" height="4" />
    </>
  ),
  review: (
    <>
      <rect x="1" y="1" width="22" height="14" />
      <path d="M4 5 H20 M4 8 H20 M4 11 H16" className="is-glyph" />
    </>
  ),
};

function LayoutDiagram({ mode }) {
  return (
    <svg className="layout-diagram" viewBox="0 0 24 16" width="24" height="16" aria-hidden="true">
      {DIAGRAMS[mode]}
    </svg>
  );
}

const PANEL_ICONS = { workspace: PanelLeft, editor: PanelTop, terminal: PanelBottom, chat: PanelRight };

// On the right the terminal shares the chat's slot, so the chat's panel icon
// would make the two toggles look alike.
const panelIcon = (panel, terminalPosition) => (
  panel === 'terminal' && terminalPosition === 'right' ? SquareTerminal : PANEL_ICONS[panel]
);

const PANEL_ORDER = ['workspace', 'editor', 'terminal', 'chat'];

export default function LayoutControls({ layoutMode, onSelectLayout, panels, terminalPosition = 'bottom' }) {
  const { t } = useTranslation();
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const rootRef = useRef(null);
  const available = layoutPanels(layoutMode);

  // The menu closes on a click anywhere else and on Escape, like a native one.
  useEffect(() => {
    if (!isMenuOpen) return undefined;
    const onPointerDown = (e) => {
      if (rootRef.current && !rootRef.current.contains(e.target)) setIsMenuOpen(false);
    };
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setIsMenuOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [isMenuOpen]);

  const layoutName = (mode) => t(`layout.modes.${mode}.name`);

  // The tooltip of a panel toggle: what it does, or why the layout does not
  // offer it.
  const panelTitle = (panel, capability, visible) => {
    if (capability === null) return t(`layout.panels.${panel}.absent`, { layout: layoutName(layoutMode) });
    if (capability === 'pinned' || capability === 'layout') {
      return t(`layout.panels.${panel}.isLayout`, { layout: layoutName(layoutMode) });
    }
    return t(`layout.panels.${panel}.${visible ? 'hide' : 'show'}`);
  };

  return (
    <div className="layout-controls" ref={rootRef}>
      <button
        type="button"
        className={`vscode-statusbar-item layout-controls-selector${isMenuOpen ? ' is-open' : ''}`}
        onClick={() => setIsMenuOpen(open => !open)}
        title={t('layout.selectorTitle')}
        aria-haspopup="menu"
        aria-expanded={isMenuOpen}
      >
        <LayoutDiagram mode={layoutMode} />
        <span>{layoutName(layoutMode)}</span>
        <ChevronUp size={11} />
      </button>

      {isMenuOpen && (
        <div className="layout-menu" role="menu" aria-label={t('layout.selectorTitle')}>
          <div className="layout-menu-heading">{t('layout.menuHeading')}</div>
          {LAYOUT_MODES.map(mode => (
            <button
              key={mode}
              type="button"
              role="menuitemradio"
              aria-checked={mode === layoutMode}
              className={`layout-menu-item${mode === layoutMode ? ' is-current' : ''}`}
              onClick={() => {
                setIsMenuOpen(false);
                if (mode !== layoutMode) onSelectLayout(mode);
              }}
            >
              <LayoutDiagram mode={mode} />
              <span className="layout-menu-text">
                <span className="layout-menu-name">{layoutName(mode)}</span>
                <span className="layout-menu-description">{t(`layout.modes.${mode}.description`)}</span>
              </span>
              <span className="layout-menu-check">{mode === layoutMode && <Check size={13} />}</span>
            </button>
          ))}
        </div>
      )}

      <span className="layout-controls-separator" aria-hidden="true" />

      {PANEL_ORDER.map(panel => {
        const capability = available[panel];
        const canToggle = capability === 'toggle' || capability === 'docked' || capability === 'chat-sidebar';
        // A panel that is the layout itself is always on screen.
        const visible = capability === 'pinned' || capability === 'layout' || (canToggle && panels[panel].visible);
        const Icon = panelIcon(panel, terminalPosition);
        const title = panelTitle(panel, canToggle ? 'toggle' : capability, visible);
        return (
          <button
            key={panel}
            type="button"
            className={`vscode-statusbar-item layout-controls-panel${visible ? ' is-active' : ''}`}
            onClick={canToggle ? panels[panel].onToggle : undefined}
            disabled={!canToggle}
            aria-pressed={canToggle ? visible : undefined}
            title={title}
            aria-label={title}
          >
            <Icon size={13} />
          </button>
        );
      })}
    </div>
  );
}
