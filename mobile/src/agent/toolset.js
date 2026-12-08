/**
 * What every model can do on the phone.
 *
 * The desktop lets each model in its catalog have its own features
 * (`prompt_features`: web, memory, read, write, commands, latex, …). The phone
 * does not: every model gets the same small set, the one that makes sense away
 * from the computer, and the system prompt describes exactly that set.
 *
 *   read   list_files, read_file, search_files      (project files in Drive)
 *   write  edit_file, create_file                    (each change approved)
 *   web    web_search, fetch_page                    (OpalaTex's search, or an API chosen in Settings)
 *
 * No commands, no LaTeX compilation, no checkpoints, no git: those need the
 * desktop, and the prompt says so.
 */

import { createTools } from './tools.js';
import { createWebTools } from './web.js';

export function createAgentTools({ workspace, transport, getSearch, complete, language }) {
  return [...createTools(workspace), ...createWebTools({ transport, getSearch, complete, language })];
}
