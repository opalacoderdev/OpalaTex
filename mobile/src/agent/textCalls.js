/**
 * A tool call written as text instead of issued: recognized, never executed.
 *
 * A port of the desktop's detector (`opalatex/agent_stdin.py:
 * _has_unfenced_tool_call_payload`, `memgpt_runtime._iter_serialized_tool_call_spans`,
 * `agenticblocks/utils/tool_calls.tools_accepting_arguments`). Weak or
 * misrouted models print a call — as JSON, as chat-template markup, or as the
 * bare arguments object — and end the turn; delivered as the answer, it looks
 * like work that nobody did. Only text outside fenced code blocks counts: a
 * model that *shows* JSON to the user fences it.
 */

const FENCED_BLOCK = /```[\s\S]*?```/g;
// `<tool_call>` is the Hermes/Qwen wrapper; `<function=name>` the element
// Qwen-Coder templates use. A missing closing tag still counts: a truncated
// block is a call the model failed to issue.
const MARKUP_TOOL_CALL = /<(tool_call|function_call)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/i;
const MARKUP_FUNCTION_CALL = /<function\s*=\s*[^<>\s]+\s*>[\s\S]*?(?:<\/function\s*>|$)/i;

/** `(start, end)` spans of balanced `{…}` / `[…]` blocks, strings respected. */
export function* jsonSpans(text) {
  let depth = 0;
  let start = -1;
  let inString = false;
  let escaped = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === '\\') escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === '{' || char === '[') {
      if (depth === 0) start = index;
      depth += 1;
    } else if ((char === '}' || char === ']') && depth) {
      depth -= 1;
      if (depth === 0 && start >= 0) {
        yield [start, index + 1];
        start = -1;
      }
    }
  }
}

/** Parsed JSON with the shape of a tool call rather than of data. */
export function isToolCallPayload(value) {
  if (Array.isArray(value)) return value.some(isToolCallPayload);
  if (!value || typeof value !== 'object') return false;
  if ('tool_calls' in value) return true;
  if (value.function && typeof value.function === 'object' && typeof value.function.name === 'string') return true;
  if (typeof value.tool_name === 'string') return true;
  return typeof value.name === 'string' && ('arguments' in value || 'parameters' in value);
}

/**
 * Names of the tools whose parameters exactly fit `args`: every key declared,
 * every required key present. Tools with no required parameter fit only with
 * `includeOptionalOnly` — almost any small object is a subset of optional keys.
 * A diagnostic, never a dispatcher.
 */
export function toolsAcceptingArguments(args, tools, { includeOptionalOnly = false } = {}) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return [];
  const keys = Object.keys(args);
  if (!keys.length) return [];
  return tools
    .filter((tool) => {
      const properties = Object.keys(tool.parameters?.properties || {});
      const required = tool.parameters?.required || [];
      if (!required.length && !includeOptionalOnly) return false;
      return required.every((key) => keys.includes(key)) && keys.every((key) => properties.includes(key));
    })
    .map((tool) => tool.name);
}

function parse(text) {
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

/** True when a tool call appears, as text, outside every fenced code block. */
export function hasTextToolCall(response, tools = []) {
  const unfenced = String(response || '').replace(FENCED_BLOCK, ' ');
  if (MARKUP_TOOL_CALL.test(unfenced) || MARKUP_FUNCTION_CALL.test(unfenced)) return true;
  for (const [start, end] of jsonSpans(unfenced)) {
    const parsed = parse(unfenced.slice(start, end));
    if (!parsed.ok) continue;
    if (isToolCallPayload(parsed.value)) return true;
    if (toolsAcceptingArguments(parsed.value, tools).length) return true;
  }
  // The whole answer is one object of a tool's parameters, optional ones included.
  const whole = parse(unfenced.trim());
  return whole.ok && toolsAcceptingArguments(whole.value, tools, { includeOptionalOnly: true }).length > 0;
}
