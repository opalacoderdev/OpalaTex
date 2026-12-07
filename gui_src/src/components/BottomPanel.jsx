import { useCallback, useRef, useState, useEffect } from 'react';
import { AlertCircle, Bot, Trash, Maximize2, Minimize2, ChevronUp, ChevronDown, PanelBottom, PanelRight, Plus, X, ZoomIn, ZoomOut } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useTextContextMenu } from '../hooks/useTextContextMenu.js';
import { readSelectionWithin } from '../utils/documentSelection.js';
import TextContextMenu from './TextContextMenu.jsx';
import TerminalInstance from './TerminalInstance.jsx';
import { useCustomDialog } from './modals/CustomDialogProvider';
import { AGENT_CLIS_PATH, announceExternalAccess, launchAgentInTerminal } from '../utils/agentLauncher.js';
import { getPreference, setPreference } from '../utils/preferences';
import {
  TERMINAL_FONT_SIZE_DEFAULT,
  TERMINAL_FONT_SIZE_MAX,
  TERMINAL_FONT_SIZE_MIN,
  TERMINAL_FONT_SIZE_STORAGE_KEY,
  clampTerminalFontSize,
} from '../hooks/useTerminal';

// Bottom panel with Output / Problems / Thinking / Terminal tabs.
export default function BottomPanel({
  activeBottomTab,
  setActiveBottomTab,
  isTerminalCollapsed,
  setIsTerminalCollapsed,
  terminalLogs,
  thinkingFocus,
  onClearThinkingFocus,
  setTerminalLogs,
  problems,
  setProblems,
  bottomPanelHeight,
  activeProject,
  terminalRef,
  terminalInstanceRef,
  logEndRef,
  startResizing,
  isBottomMaximized,
  onToggleMaximizeBottom,
  achievementsMemory,
  theme,
  uiScale,
  // The studio layout gives the panel a grid cell of its own, so it fills that
  // cell and the row is resized by the layout's handle instead of the panel's.
  fillContainer,
  // The CLI layout makes the panel the centre of the window, so it can be
  // neither collapsed nor maximized there and those two buttons are not shown.
  isPinned = false,
  // The IDE layout can put the panel in a cell of its own instead of under the
  // editor: on the right, in the chat's slot, or in the centre when the editor
  // is hidden (utils/ideArrangement.js). In a cell there is no tab strip to
  // collapse to, so the collapse button hides the panel, and there is nothing
  // to maximize over.
  isInCell = false,
  // Where the IDE layout keeps the panel ('bottom' | 'right'), and how to move
  // it. Null outside the IDE layout, where the panel has one place.
  terminalPosition = null,
  onMoveTerminal = null,
}) {
  const { t } = useTranslation();
  const contentRef = useRef(null);
  const tabListRef = useRef(null);
  // In a narrow cell the tab list scrolls sideways (index.css), so the active
  // tab is brought into view rather than left scrolled off the end. Only the
  // list's own scroll offset moves; nothing around it is scrolled.
  useEffect(() => {
    const list = tabListRef.current;
    const active = list?.querySelector('.vscode-bottom-tab.active');
    if (!list || !active) return;
    const start = active.offsetLeft;
    const end = start + active.offsetWidth;
    if (start < list.scrollLeft) list.scrollLeft = start;
    else if (end > list.scrollLeft + list.clientWidth) list.scrollLeft = end - list.clientWidth;
  }, [activeBottomTab, isInCell, fillContainer]);
  const logsContainerRef = useRef(null);
  const logScrollFrameRef = useRef(null);
  const terminalInstancesRef = useRef({});
  const [terminals, setTerminals] = useState(['main-1']);
  const [activeTermId, setActiveTermId] = useState('main-1');
  const [termCounter, setTermCounter] = useState(1);
  // Tabs that run a coding agent's CLI (agentLauncher.js) show its name.
  const [terminalLabels, setTerminalLabels] = useState({});
  const [agentMenu, setAgentMenu] = useState(null); // null (closed) | { agents: [...] | null }
  const [agentLaunching, setAgentLaunching] = useState(false);
  const { showAlert, showConfirm } = useCustomDialog();

  const openAgentMenu = () => {
    if (agentMenu) { setAgentMenu(null); return; }
    setAgentMenu({ agents: null });
    fetch(AGENT_CLIS_PATH)
      .then(r => (r.ok ? r.json() : null))
      .then(data => setAgentMenu(prev => (prev ? { agents: data?.agents || [] } : prev)))
      .catch(() => setAgentMenu(prev => (prev ? { agents: [] } : prev)));
  };

  const launchAgent = async (agent) => {
    setAgentMenu(null);
    if (terminals.length >= 3) {
      await showAlert(t('agentLauncher.tooManyTerminals', 'Close a terminal first: the panel holds at most 3.'));
      return;
    }
    const nextId = termCounter + 1;
    const termId = `main-${nextId}`;
    setAgentLaunching(true);
    try {
      const result = await launchAgentInTerminal(
        { agent, projectPath: activeProject.project_path, termId },
        { fetchImpl: (...args) => fetch(...args), confirm: showConfirm, t, notify: announceExternalAccess },
      );
      if (result.ok) {
        // The tab is added only now: its stream attaches to the shell the
        // launch started. Added earlier, it would have started a shell of its own.
        setTermCounter(nextId);
        setTerminals(prev => [...prev, termId]);
        setTerminalLabels(prev => ({ ...prev, [termId]: result.label }));
        setActiveTermId(termId);
      } else if (!result.cancelled) {
        await showAlert(result.error, t('agentLauncher.failedTitle', 'Could not open {{agent}}', { agent: agent.label }));
      }
    } finally {
      setAgentLaunching(false);
    }
  };
  const { menu, onContextMenu, handleCopy, handlePaste, handleSelectAll, close } = useTextContextMenu({
    getSelection: (e) => {
      if (activeBottomTab === 'terminal') {
        return terminalInstancesRef.current[activeTermId]?.getSelection?.() || '';
      }
      return readSelectionWithin(e.currentTarget);
    },
  });
  const [autoScroll, setAutoScroll] = useState(true);
  // One font size shared by every terminal in the panel: a per-instance size
  // would leave the hidden tabs behind and change under the user on switching.
  // This tunes the terminal on top of the global interface scale rather than
  // replacing it — see utils/uiScale.js.
  const [terminalFontSize, setTerminalFontSize] = useState(() =>
    clampTerminalFontSize(getPreference(TERMINAL_FONT_SIZE_STORAGE_KEY, TERMINAL_FONT_SIZE_DEFAULT)));

  const changeTerminalFontSize = useCallback((next) => {
    setTerminalFontSize((prev) => {
      const clamped = clampTerminalFontSize(typeof next === 'function' ? next(prev) : next);
      setPreference(TERMINAL_FONT_SIZE_STORAGE_KEY, clamped);
      return clamped;
    });
  }, []);

  const zoomTerminalIn = useCallback(() => changeTerminalFontSize((prev) => prev + 1), [changeTerminalFontSize]);
  const zoomTerminalOut = useCallback(() => changeTerminalFontSize((prev) => prev - 1), [changeTerminalFontSize]);
  const resetTerminalZoom = useCallback(() => changeTerminalFontSize(TERMINAL_FONT_SIZE_DEFAULT), [changeTerminalFontSize]);

  const handleScroll = (e) => {
    const { scrollTop, scrollHeight, clientHeight } = e.target;
    // Consider "at bottom" if within 30px of the bottom
    const isAtBottom = scrollHeight - scrollTop - clientHeight < 30;
    setAutoScroll(isAtBottom);
  };

  useEffect(() => {
    if (!autoScroll || !logEndRef?.current || logScrollFrameRef.current !== null) return;

    logScrollFrameRef.current = requestAnimationFrame(() => {
      logScrollFrameRef.current = null;
      logEndRef.current?.scrollIntoView({ block: 'end', behavior: 'auto' });
    });
  }, [terminalLogs, autoScroll, logEndRef]);

  useEffect(() => () => {
    if (logScrollFrameRef.current !== null) {
      cancelAnimationFrame(logScrollFrameRef.current);
    }
  }, []);

  const selectTab = (tab) => {
    setActiveBottomTab(tab);
    if (isTerminalCollapsed) setIsTerminalCollapsed(false);
  };

  const clearTitle = activeBottomTab === 'output'
    ? t('bottomPanel.clearOutput')
    : activeBottomTab === 'thinking'
      ? 'Clear Thinking Logs'
      : t('bottomPanel.clearProblems');

  return (
    <>
      <TextContextMenu
        menu={menu}
        onClose={close}
        onCopy={handleCopy}
        onPaste={handlePaste}
        onSelectAll={
          activeBottomTab === 'terminal'
            ? () => {
                const term = terminalInstancesRef.current[activeTermId];
                close();
                if (term) {
                  term.selectAll();
                  setTimeout(() => term.focus(), 50);
                }
              }
            : () => handleSelectAll(contentRef)
        }
      />
      {/* Vertical resize handle */}
      {!fillContainer && !isTerminalCollapsed && !isBottomMaximized && (
        <div
          className="vscode-resizer-vertical"
          onMouseDown={(e) => startResizing(e, 'bottom')}
        />
      )}

      <div
        className="vscode-bottom-panel"
        style={fillContainer
          ? { height: '100%', minHeight: 0 }
          : { height: isTerminalCollapsed ? '30px' : isBottomMaximized ? '100%' : `${bottomPanelHeight}px` }}
      >
        {/* Tab header */}
        <div className="vscode-bottom-tabs">
          <div className="vscode-bottom-tab-list" ref={tabListRef}>
            {['output', 'problems', 'thinking', 'terminal'].map((tab) => (
              <span
                key={tab}
                className={`vscode-bottom-tab ${activeBottomTab === tab ? 'active' : ''}`}
                onClick={() => selectTab(tab)}
              >
                {tab === 'output' && t('bottomPanel.outputTab')}
                {tab === 'problems' && (
                  <>
                    {t('bottomPanel.problemsTab')}{' '}
                    {problems.length > 0 && (
                      <span style={{ marginLeft: '4px', background: 'var(--vscode-errorForeground)', color: 'var(--vscode-bg)', borderRadius: '10px', padding: '0 6px', fontSize: '11px', fontWeight: 'bold' }}>
                        {problems.length}
                      </span>
                    )}
                  </>
                )}
                {tab === 'terminal' && t('bottomPanel.terminalTab')}
                {tab === 'thinking' && 'Agent Thinking'}
              </span>
            ))}
          </div>

          <div className="flex items-center" style={{ gap: '8px' }}>
            {(activeBottomTab === 'output' || activeBottomTab === 'problems' || activeBottomTab === 'thinking') && (
              <button
                onClick={() => {
                  if (activeBottomTab === 'output') {
                    setTerminalLogs(prev => prev.filter(log => ['thought', 'reflection'].includes(log.type)));
                  } else if (activeBottomTab === 'thinking') {
                    setTerminalLogs(prev => prev.filter(log => !['thought', 'reflection', 'stream_chunk'].includes(log.type)));
                  } else if (activeBottomTab === 'problems') {
                    setProblems([]);
                  }
                }}
                className="vscode-bottom-panel-clear-btn"
                title={clearTitle}
              >
                <Trash size={12} />
                <span>{t('bottomPanel.clear')}</span>
              </button>
            )}
            {activeBottomTab === 'terminal' && !isTerminalCollapsed && (
              <div className="flex items-center" style={{ gap: '2px' }}>
                <button
                  onClick={zoomTerminalOut}
                  disabled={terminalFontSize <= TERMINAL_FONT_SIZE_MIN}
                  className="vscode-bottom-panel-clear-btn"
                  title={t('bottomPanel.terminalZoomOut', 'Decrease terminal font size (Ctrl+-)')}
                  style={{ opacity: terminalFontSize <= TERMINAL_FONT_SIZE_MIN ? 0.4 : 1 }}
                >
                  <ZoomOut size={12} />
                </button>
                <button
                  onClick={resetTerminalZoom}
                  className="vscode-bottom-panel-clear-btn"
                  title={t('bottomPanel.terminalZoomReset', 'Reset terminal font size (Ctrl+0)')}
                  style={{ minWidth: '34px', justifyContent: 'center' }}
                >
                  {terminalFontSize}px
                </button>
                <button
                  onClick={zoomTerminalIn}
                  disabled={terminalFontSize >= TERMINAL_FONT_SIZE_MAX}
                  className="vscode-bottom-panel-clear-btn"
                  title={t('bottomPanel.terminalZoomIn', 'Increase terminal font size (Ctrl++)')}
                  style={{ opacity: terminalFontSize >= TERMINAL_FONT_SIZE_MAX ? 0.4 : 1 }}
                >
                  <ZoomIn size={12} />
                </button>
              </div>
            )}
            {onMoveTerminal && (
              <button
                onClick={() => onMoveTerminal(terminalPosition === 'right' ? 'bottom' : 'right')}
                style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--vscode-text-subtle)' }}
                title={terminalPosition === 'right' ? t('bottomPanel.moveToBottom') : t('bottomPanel.moveToRight')}
                aria-label={terminalPosition === 'right' ? t('bottomPanel.moveToBottom') : t('bottomPanel.moveToRight')}
              >
                {terminalPosition === 'right' ? <PanelBottom size={12} /> : <PanelRight size={12} />}
              </button>
            )}
            {!isPinned && isInCell && (
              <button
                onClick={() => setIsTerminalCollapsed(true)}
                style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--vscode-text-subtle)' }}
                title={t('bottomPanel.hidePanel')}
                aria-label={t('bottomPanel.hidePanel')}
              >
                <X size={14} />
              </button>
            )}
            {!isPinned && !isInCell && (
            <button
              onClick={() => {
                if (isBottomMaximized) {
                  onToggleMaximizeBottom();
                } else {
                  setIsTerminalCollapsed(!isTerminalCollapsed);
                }
              }}
              style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--vscode-text-subtle)' }}
              title={isTerminalCollapsed ? t('bottomPanel.expandPanel') : isBottomMaximized ? t('bottomPanel.restorePanel') : t('bottomPanel.collapsePanel')}
            >
              {isTerminalCollapsed ? <ChevronUp size={14} /> : isBottomMaximized ? <Minimize2 size={12} /> : <ChevronDown size={14} />}
            </button>
            )}
            {!isPinned && !isInCell && !isTerminalCollapsed && !isBottomMaximized && (
              <button
                onClick={onToggleMaximizeBottom}
                style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--vscode-text-subtle)' }}
                title={t('bottomPanel.maximizePanel')}
              >
                <Maximize2 size={12} />
              </button>
            )}
          </div>
        </div>

        {/* Panel content — always mounted so xterm is never destroyed on collapse */}
        <div
          ref={contentRef}
          style={{ display: isTerminalCollapsed ? 'none' : 'block', height: 'calc(100% - 30px)', width: '100%' }}
          onContextMenu={onContextMenu}
        >

            {/* Output tab */}
            {activeBottomTab === 'output' && (
              <div 
                className="vscode-logs" 
                style={{ height: '100%', overflowY: 'auto', padding: '8px' }}
                ref={logsContainerRef}
                onScroll={handleScroll}
              >
                {terminalLogs.filter(log => !['thought', 'reflection'].includes(log.type)).length === 0 ? (
                  <div style={{ color: 'var(--vscode-text-muted)', fontStyle: 'italic' }}>
                    {t('bottomPanel.noLogs')}
                  </div>
                ) : (
                  terminalLogs
                    .filter(log => !['thought', 'reflection'].includes(log.type))
                    .map((log, i) => {
                      let colorStyle = { color: 'var(--vscode-text-fg)' };
                      let label = 'SYSTEM';
                      let bgColor = 'transparent';
                      let borderColor = 'transparent';

                      if (log.type === 'error') { 
                        colorStyle = { color: 'var(--vscode-errorForeground)', fontWeight: 'bold' }; 
                        label = 'ERROR'; 
                        bgColor = 'rgba(244, 135, 113, 0.08)';
                        borderColor = 'var(--vscode-errorForeground)';
                      }
                      else if (log.type === 'info') { 
                        colorStyle = { color: 'var(--vscode-fg-link)' }; 
                        label = 'INFO'; 
                      }
                      else if (log.type === 'tool_call') { 
                        colorStyle = { color: 'var(--vscode-textPreformat-foreground)' }; 
                        label = 'TOOL'; 
                        bgColor = 'rgba(215, 186, 125, 0.08)';
                        borderColor = 'var(--vscode-textPreformat-foreground)';
                      }
                      else if (log.type === 'tool_result') { 
                        colorStyle = { color: 'var(--vscode-fg-success)' }; 
                        label = 'RESULT'; 
                        bgColor = 'rgba(137, 212, 165, 0.08)';
                        borderColor = 'var(--vscode-fg-success)';
                      }

                      return (
                        <div key={i} style={{ 
                          padding: '6px 8px',
                          marginBottom: '6px', 
                          wordBreak: 'break-word',
                          backgroundColor: bgColor,
                          borderLeft: `3px solid ${borderColor}`,
                          borderRadius: '2px'
                        }}>
                          <div style={{ display: 'flex', alignItems: 'center', marginBottom: '4px', fontSize: '11px', opacity: 0.8 }}>
                            <span style={{ color: 'var(--vscode-text-muted)', marginRight: '6px' }}>[{log.timestamp}]</span>
                            <span style={{ fontWeight: 'bold', marginRight: '6px', color: colorStyle.color }}>[{label}]</span>
                            {log.agent && <span style={{ color: 'var(--vscode-fg-info)', fontWeight: 'bold' }}>@{log.agent}</span>}
                          </div>
                          <div style={{ whiteSpace: 'pre-wrap', fontFamily: 'Consolas, monospace', fontSize: '12px', color: 'var(--vscode-text-fg)' }}>
                            {log.message}
                          </div>
                        </div>
                      );
                  })
                )}
                <div ref={logEndRef} />
              </div>
            )}

            {/* Problems tab */}
            {activeBottomTab === 'problems' && (
              <div className="vscode-problems-list" style={{ padding: '8px', overflowY: 'auto', height: '100%', color: 'var(--vscode-text-fg)', fontFamily: 'Consolas, monospace', fontSize: '12px' }}>
                {problems.length === 0 ? (
                  <div style={{ color: 'var(--vscode-text-muted)', fontStyle: 'italic', padding: '8px' }}>{t('bottomPanel.noProblems')}</div>
                ) : (
                  problems.map((prob) => (
                    <div key={prob.id} style={{ display: 'flex', gap: '8px', alignItems: 'flex-start', borderBottom: '1px solid var(--vscode-border)', padding: '6px 0' }}>
                      <AlertCircle size={14} style={{ color: 'var(--vscode-errorForeground)', flexShrink: 0, marginTop: '2px' }} />
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '2px' }}>
                          <div style={{ fontWeight: 'bold', color: 'var(--vscode-errorForeground)' }}>
                            [{prob.timestamp}] {t('bottomPanel.errorIn', { tool: prob.tool })}
                          </div>
                        </div>
                        <pre style={{ whiteSpace: 'pre-wrap', margin: 0, color: 'var(--vscode-text-fg)', fontSize: '12px', fontFamily: 'inherit' }}>
                          {prob.message}
                        </pre>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}

            {/* Thinking tab: the whole reasoning, live or of one past message.
                The chat only previews it (the user's design), and a bubble
                holding tens of thousands of tokens is what froze the window. */}
            {activeBottomTab === 'thinking' && thinkingFocus && (
              <div className="vscode-logs" style={{ height: '100%', overflowY: 'auto', padding: '8px' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '8px' }}>
                  <span style={{ fontSize: '11px', color: 'var(--vscode-text-muted)' }}>
                    {t('bottomPanel.thinkingOfMessage', 'Reasoning of the selected message')}
                  </span>
                  <button type="button" className="vscode-button-secondary" style={{ fontSize: '11px' }}
                          onClick={onClearThinkingFocus}>
                    {t('bottomPanel.thinkingBackToLive', 'Back to the current turn')}
                  </button>
                </div>
                {thinkingFocus.loading ? (
                  <div style={{ color: 'var(--vscode-text-muted)', fontStyle: 'italic' }}>
                    {t('bottomPanel.thinkingLoading', 'Loading…')}
                  </div>
                ) : thinkingFocus.error ? (
                  <div style={{ color: 'var(--vscode-errorForeground, #f48771)' }}>
                    {t('bottomPanel.thinkingLoadError', 'This message\'s reasoning could not be loaded.')}
                  </div>
                ) : (
                  <pre style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontFamily: 'Consolas, monospace', fontSize: '12px', color: 'var(--vscode-text-fg)', opacity: 0.9 }}>
                    {thinkingFocus.content || t('bottomPanel.thinkingEmpty', 'No reasoning was recorded for this message.')}
                  </pre>
                )}
              </div>
            )}

            {activeBottomTab === 'thinking' && !thinkingFocus && (
              <div 
                className="vscode-logs" 
                style={{ height: '100%', overflowY: 'auto', padding: '8px' }}
                ref={logsContainerRef}
                onScroll={handleScroll}
              >
                {terminalLogs.filter(log => ['thought', 'reflection', 'stream_chunk'].includes(log.type)).length === 0 ? (
                  <div style={{ color: 'var(--vscode-text-muted)', fontStyle: 'italic' }}>
                    No agent thinking recorded in this turn yet.
                  </div>
                ) : (
                  terminalLogs
                    .filter(log => ['thought', 'reflection', 'stream_chunk'].includes(log.type))
                    .map((log, i) => {
                      let colorStyle = { color: 'var(--vscode-fg-magenta)' };
                      let label = 'THINKING';

                      if (log.type === 'reflection') { colorStyle = { color: 'var(--vscode-fg-teal)' }; label = 'REFLECTION'; }
                      else if (log.type === 'stream_chunk') { colorStyle = { color: 'var(--vscode-fg-magenta)' }; label = 'STREAM'; }

                      return (
                        <div key={i} style={{ padding: '4px 8px', marginBottom: '6px', wordBreak: 'break-word' }}>
                          <div style={{ fontSize: '11px', color: 'var(--vscode-text-muted)', marginBottom: '4px' }}>
                             [{log.timestamp}] - <span style={{ color: colorStyle.color, fontStyle: 'italic' }}>{label}</span> {log.agent && `(@${log.agent})`}
                          </div>
                          <div style={{ whiteSpace: 'pre-wrap', fontFamily: 'Consolas, monospace', fontSize: '12px', color: 'var(--vscode-text-fg)', opacity: 0.9 }}>
                            {log.message}
                          </div>
                        </div>
                      );
                  })
                )}
                <div ref={logEndRef} />
              </div>
            )}


            {/* Terminal tab */}
            <div style={{ display: activeBottomTab === 'terminal' ? 'flex' : 'none', flexDirection: 'column', height: '100%', background: 'var(--vscode-terminal-bg)', overflow: 'hidden' }}>
              {!activeProject ? (
                <div style={{ color: 'var(--vscode-text-muted)', fontStyle: 'italic', padding: '16px' }}>
                  {t('bottomPanel.setProjectForTerminal')}
                </div>
              ) : (
                <>
                  <div style={{ display: 'flex', alignItems: 'center', padding: '2px 8px', background: 'var(--vscode-editor-bg)', borderBottom: '1px solid var(--vscode-border)', gap: '8px', flexShrink: 0 }}>
                    <select
                      value={activeTermId}
                      onChange={e => setActiveTermId(e.target.value)}
                      style={{ background: 'var(--vscode-input-background)', color: 'var(--vscode-input-foreground)', border: '1px solid var(--vscode-input-border)', padding: '2px 4px', fontSize: '12px', minWidth: '100px' }}
                    >
                      {terminals.map(id => (
                        <option key={id} value={id}>{terminalLabels[id] ? `${terminalLabels[id]} (${id.split('-')[1]})` : `Terminal ${id.split('-')[1]}`}</option>
                      ))}
                    </select>
                    <button
                      className="vscode-button"
                      style={{ padding: '2px 6px', fontSize: '12px', background: 'transparent', color: 'var(--vscode-foreground)' }}
                      onClick={() => {
                        if (terminals.length >= 3) return;
                        const nextId = termCounter + 1;
                        setTermCounter(nextId);
                        const newTerm = `main-${nextId}`;
                        
                        // Notify backend to start terminal immediately
                        fetch('/api/terminal/start', {
                          method: 'POST',
                          headers: { 'Content-Type': 'application/json' },
                          body: JSON.stringify({ term_id: newTerm, projectPath: activeProject.project_path }),
                        }).catch(e => console.error(e));
                        
                        setTerminals([...terminals, newTerm]);
                        setActiveTermId(newTerm);
                      }}
                      title="New Terminal"
                      disabled={terminals.length >= 3}
                    >
                      +
                    </button>
                    <div style={{ position: 'relative' }}>
                      <button
                        className="vscode-button"
                        style={{ padding: '2px 6px', fontSize: '12px', background: 'transparent', color: 'var(--vscode-foreground)', display: 'flex', alignItems: 'center', gap: '4px' }}
                        onClick={openAgentMenu}
                        disabled={agentLaunching}
                        title={t('agentLauncher.buttonTitle', 'Open a coding agent in a new terminal, connected to OpalaTex')}
                        aria-haspopup="menu"
                        aria-expanded={Boolean(agentMenu)}
                      >
                        <Bot size={13} />
                      </button>
                      {agentMenu && (
                        <div
                          role="menu"
                          style={{ position: 'absolute', top: '100%', left: 0, zIndex: 50, minWidth: '220px', background: 'var(--vscode-menu-background, var(--vscode-editor-bg))', border: '1px solid var(--vscode-border)', boxShadow: '0 2px 8px rgba(0,0,0,0.3)', padding: '4px 0', fontSize: '12px' }}
                          onMouseLeave={() => setAgentMenu(null)}
                        >
                          {agentMenu.agents === null ? (
                            <div style={{ padding: '4px 10px', color: 'var(--vscode-descriptionForeground)' }}>{t('agentLauncher.looking', 'Looking for installed agents…')}</div>
                          ) : agentMenu.agents.map(agent => (
                            <button
                              key={agent.id}
                              role="menuitem"
                              className="vscode-button"
                              style={{ display: 'block', width: '100%', textAlign: 'left', padding: '4px 10px', background: 'transparent', color: 'var(--vscode-foreground)', border: 'none' }}
                              onClick={() => launchAgent(agent)}
                              title={agent.path || t('agentLauncher.notFoundHint', '{{command}} was not found on the terminal\'s PATH', { command: agent.executable })}
                            >
                              {agent.label}
                              {!agent.path && (
                                <span style={{ color: 'var(--vscode-descriptionForeground)' }}> — {t('agentLauncher.notInstalled', 'not found')}</span>
                              )}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                    {terminals.length > 1 && (
                      <button
                        className="vscode-button"
                        style={{ padding: '2px 6px', background: 'transparent', color: 'var(--vscode-errorForeground)' }}
                        onClick={() => {
                          const newTerms = terminals.filter(t => t !== activeTermId);
                          setTerminals(newTerms);
                          setActiveTermId(newTerms[newTerms.length - 1]);
                          delete terminalInstancesRef.current[activeTermId];
                          // An agent's tab ends its session with the tab, so no
                          // agent keeps running out of sight. Plain shells keep
                          // their existing behaviour.
                          if (terminalLabels[activeTermId]) {
                            fetch('/api/terminal/temp/kill', {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ term_id: activeTermId }),
                            }).catch(() => {});
                          }
                        }}
                        title="Close Terminal"
                      >
                        <Trash size={12} />
                      </button>
                    )}
                  </div>
                  {/* `minHeight: 0` is load-bearing: without it this flex item keeps its
                      default `min-height: auto`, so it can never shrink below the pixel
                      height xterm gives its own screen element. FitAddon measures this
                      box, so the terminal would keep proposing the row count it already
                      had, overflow the panel, and hide the prompt below the clipped edge
                      with no scrollbar to reach it. */}
                  <div style={{ flex: 1, minHeight: 0, minWidth: 0, position: 'relative', overflow: 'hidden' }}>
                    {terminals.map(id => (
                      <TerminalInstance
                        key={id}
                        termId={id}
                        activeProject={activeProject}
                        activeBottomTab={activeBottomTab}
                        bottomPanelHeight={bottomPanelHeight}
                        isTerminalCollapsed={isTerminalCollapsed}
                        theme={theme}
                        isActive={id === activeTermId}
                        onMount={(term) => terminalInstancesRef.current[id] = term}
                        fontSize={terminalFontSize}
                        uiScale={uiScale}
                        onZoomIn={zoomTerminalIn}
                        onZoomOut={zoomTerminalOut}
                        onZoomReset={resetTerminalZoom}
                      />
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
      </div>
    </>
  );
}
