// Joins a workspace node's project-relative path onto the project's absolute
// path. The file tree reports paths relative to the project root with the
// server OS's separator (`os.path.relpath`), while the project path is the
// absolute path the backend stored, so the result takes the project path's
// own separator: backslashes for a Windows path (one with a backslash or a
// drive letter), forward slashes otherwise. An empty relative path is the
// project root itself.
export function absoluteNodePath(projectPath, relativePath) {
  const root = String(projectPath || '');
  if (!root) return '';
  const windows = root.includes('\\') || /^[a-z]:/i.test(root);
  const sep = windows ? '\\' : '/';
  const segments = String(relativePath || '')
    .split(/[\\/]+/)
    .filter((segment) => segment && segment !== '.');
  const base = /^[a-z]:[\\/]?$/i.test(root) || root === '/'
    ? root.replace(/[\\/]?$/, sep)
    : root.replace(/[\\/]+$/, '');
  if (!segments.length) return base;
  return base.endsWith(sep) ? `${base}${segments.join(sep)}` : `${base}${sep}${segments.join(sep)}`;
}
