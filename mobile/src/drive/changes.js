/**
 * Bring a project index up to date from Drive's change list, when that is safe.
 *
 * A sync used to walk the whole project folder every time, one listing per
 * folder. Drive's change list says what changed in the account since a token;
 * most syncs find nothing in this project, or a file whose content changed
 * (the desktop rewriting `chats.json`, this phone uploading its journal).
 *
 * Only changes whose effect on the index is certain are applied here:
 *
 *   - a known file whose content changed, same name, same folder → updated
 *   - a new file in a known folder → added, by the index's own rule for two
 *     files of one name (the most recently modified wins)
 *   - a known folder that kept its name and place → nothing to do
 *   - anything outside the project → ignored
 *
 * Everything else — a file or folder removed, trashed, renamed or moved, a new
 * folder — answers `rebuild`, and the caller walks the project again. A
 * removal is not patched because the index keeps one file per path: the file
 * it dropped for a same-named, newer one would have to come back, and only a
 * walk knows it exists.
 */

import { FOLDER_MIME, isIndexable, nodeFrom } from './client.js';

/**
 * @returns {'unchanged' | 'updated' | 'rebuild'} — the index is changed in place
 *          only for 'updated'; on 'rebuild' it may be partly updated and must
 *          be replaced.
 */
export function applyChanges(index, changes) {
  const folderPathById = new Map([...index.folders].map(([path, id]) => [id, path]));
  const filePathById = new Map([...index.files].map(([path, node]) => [node.id, path]));
  let updated = false;

  for (const change of changes) {
    const id = change.fileId || change.file?.id;
    if (!id) continue;
    const file = change.file;
    const knownFolder = folderPathById.get(id);
    const knownFile = filePathById.get(id);
    const gone = change.removed || !file || file.trashed;

    if (gone) {
      if (knownFolder !== undefined || knownFile !== undefined) return 'rebuild';
      continue;
    }

    const parents = Array.isArray(file.parents) ? file.parents : [];
    const parentPath = parents.map((parent) => folderPathById.get(parent)).find((path) => path !== undefined);
    const name = String(file.name || '');
    const path = parentPath === undefined ? undefined : parentPath ? `${parentPath}/${name}` : name;

    if (knownFolder !== undefined) {
      // The root's own entry has no path inside the project to compare.
      if (knownFolder === '' || path === knownFolder) continue;
      return 'rebuild';
    }
    if (file.mimeType === FOLDER_MIME) {
      if (parentPath !== undefined) return 'rebuild';
      continue;
    }
    if (knownFile !== undefined) {
      if (path !== knownFile) return 'rebuild';
      index.files.set(knownFile, nodeFrom(file));
      updated = true;
      continue;
    }
    if (parentPath === undefined || !isIndexable(file)) continue;
    if (!name || name === '.' || name === '..' || name.includes('/')) continue;
    const node = nodeFrom(file);
    const previous = index.files.get(path);
    if (previous && previous.modifiedTime >= node.modifiedTime) continue;
    index.files.set(path, node);
    filePathById.set(id, path);
    updated = true;
  }
  return updated ? 'updated' : 'unchanged';
}
