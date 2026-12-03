// Which document the study layout shows (utils/layoutModes.js: `study`).
//
// The layout is a PDF reader. Entering it keeps the open tab when the tab
// already is a PDF to read — a standalone `.pdf`, or a LaTeX source, whose
// compiled PDF the editor then shows alone (`EditorPanel`'s study view) —
// and otherwise asks which of the project's PDFs to open.

const LATEX_SOURCE = /\.(tex|ltx)$/i;
const PDF = /\.pdf$/i;

/** Is `filePath` a PDF the study layout can show as it is? */
export const isStudyDocument = (filePath) => (
  typeof filePath === 'string' && (PDF.test(filePath) || LATEX_SOURCE.test(filePath))
);

/** Does entering the study layout with `filePath` open need the PDF picker? */
export const studyNeedsPdfPicker = (filePath) => !isStudyDocument(filePath);

/**
 * Whether the study layout should offer its picker for the project now open.
 * A project switch closes every tab at once but lists the new project's files
 * later, so it waits for `filesProjectPath` (the project the file tree was
 * listed for) to be that project, and asks once per project (`promptedProject`
 * being the one it last asked for).
 */
export function shouldOfferStudyPicker({ layoutMode, projectPath, filesProjectPath, promptedProject, selectedFile }) {
  if (layoutMode !== 'study' || !projectPath) return false;
  if (filesProjectPath !== projectPath || promptedProject === projectPath) return false;
  return studyNeedsPdfPicker(selectedFile);
}

/**
 * The project's PDFs, from the explorer's file tree
 * (`{ name, path, isDirectory, children }`), sorted by path.
 */
export function projectPdfFiles(tree) {
  const out = [];
  const walk = (nodes) => {
    for (const node of nodes || []) {
      if (node.isDirectory) walk(node.children);
      else if (PDF.test(String(node.name || node.path || ''))) out.push({ name: node.name, path: node.path });
    }
  };
  walk(tree);
  return out.sort((a, b) => String(a.path).localeCompare(String(b.path)));
}
