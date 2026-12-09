/**
 * The agent turn: ask the model, run the tools it calls, repeat, answer.
 *
 * Bounded twice, so a model that will not stop cannot run up a bill: a step
 * limit for the whole turn, and a breaker that ends the turn when the same
 * failing call is repeated. A call to an unknown tool, or with arguments that
 * are not a JSON object, is answered with that error as the tool result —
 * never rewritten into some other call. Arguments that are not JSON at all
 * are handled below.
 *
 * Three failures the desktop learned to correct are corrected here the same
 * way (opalatex/agent_stdin.py), each at most twice before the turn fails with
 * a diagnostic. The correction is a `system` message — runtime feedback, never
 * words put in the user's mouth:
 *
 * - an empty answer, no text and no call: the silent turn is dropped and the
 *   model asked for an answer;
 * - a tool call written as text (textCalls.js): nothing executes it, and it is
 *   not delivered as the answer — it would look like work nobody did;
 * - Ollama refusing the model's own tool call as invalid JSON: the model is
 *   asked to re-issue it with valid JSON.
 *
 * A native call whose arguments are not valid JSON was never issued in full:
 * typically the response was cut off at the output-token limit while writing
 * them (agenticblocks/utils/tool_calls.py). It is not run and does not enter
 * the history as a call, because a strict endpoint refuses every later request
 * that carries it ("function arguments must contain valid JSON"). The model
 * gets a `system` alert instead, telling it to split the work when the cause
 * was the limit; repeats of the same call stop the turn like any repeated
 * failure.
 */

import { AgentLimitError } from './errors.js';
import { hasTextToolCall } from './textCalls.js';
import { ToolInputError } from './tools.js';

export const MAX_STEPS = 16;
export const MAX_REPEATED_FAILURES = 3;
export const MAX_CORRECTIONS = 2;

export const EMPTY_RESPONSE_NUDGE =
  'Your last run ended without a user-facing response. Reply now with a non-empty '
  + 'final response: report what was actually done and verified, and state plainly '
  + 'anything that is still unfinished. Use a tool only if more work is required.';

export const TEXT_TOOL_CALL_NUDGE =
  'Your last message contained a tool call written as text (JSON, or '
  + '<tool_call>/<function=...> markup). Text is never a tool call and nothing '
  + "executes it. If you still need that action, issue it now through the provider's "
  + 'native tool-calling protocol. If the work is already done, reply with the final '
  + 'user-facing answer as plain text.';

export const OLLAMA_TOOL_CALL_JSON_ALERT =
  'SYSTEM ALERT: Ollama rejected the previous native tool call because its arguments '
  + 'were not valid JSON. Retry the same action through the native tool-calling API '
  + 'with valid, compact JSON arguments: inside a JSON string, write a line break as '
  + '\\n and a backslash as \\\\, never as a raw character.';

/**
 * Ollama parses tool-call arguments on the server, so a model that writes a raw
 * newline or backslash in a JSON string gets an error instead of a call. The
 * wordings differ between Ollama versions (agenticblocks/utils/tool_calls.py).
 */
export function isOllamaToolCallJsonError(error) {
  const message = String(error?.message || error || '').toLowerCase();
  return message.includes('error parsing tool call')
    || message.includes('tool-call json was invalid')
    || message.includes('returned invalid tool call arguments');
}

/** Why a call's arguments are not valid JSON, or '' (empty text is left to the tool). */
export function toolArgumentsJsonError(argumentsText) {
  if (typeof argumentsText !== 'string' || !argumentsText.trim()) return '';
  try {
    JSON.parse(argumentsText);
    return '';
  } catch (error) {
    return error?.message || 'invalid JSON';
  }
}

/** Whether a response stopped at the output-token limit (OpenAI `length`, Anthropic `max_tokens`). */
export function stoppedAtLength(response) {
  return response?.finishReason === 'length' || response?.finishReason === 'max_tokens';
}

/** The desktop's alert for a refused call (agenticblocks malformed_tool_call_alert). */
export function malformedToolCallAlert(name, error, truncated) {
  if (truncated) {
    return `SYSTEM ALERT: Your call to '${name}' was cut off at the output-token limit before `
      + 'its arguments were complete, so it was not executed. Arguments that long do not fit '
      + 'in one response: split the work into several smaller calls (for example, write a '
      + 'long file in sections), each with short arguments.';
  }
  return `SYSTEM ALERT: Your call to '${name}' was not executed because its arguments are not `
    + `valid JSON (${error}). Issue the call again through the native tool-calling API with a `
    + 'complete, valid JSON object as its arguments.';
}

export async function runAgentTurn({ complete, messages, tools, approve, onEvent = () => {}, signal, maxSteps = MAX_STEPS }) {
  const history = [...messages];
  const byName = new Map(tools.map((tool) => [tool.name, tool]));
  const schemas = tools.map(({ name, description, parameters }) => ({ name, description, parameters }));
  const failures = new Map();
  const corrections = { empty: 0, text: 0, ollama: 0 };
  let reasoning = '';
  const progress = [];

  for (let step = 1; step <= maxSteps; step += 1) {
    signal?.throwIfAborted?.();
    onEvent({ type: 'step', step });
    let response;
    try {
      response = await complete({
        messages: history,
        tools: schemas,
        signal,
        onText: (delta) => onEvent({ type: 'text', delta }),
        onReasoning: (delta) => onEvent({ type: 'reasoning', delta }),
      });
    } catch (error) {
      if (!isOllamaToolCallJsonError(error)) throw error;
      if (corrections.ollama >= MAX_CORRECTIONS) {
        throw new AgentLimitError(`Ollama kept rejecting the model's tool calls as invalid JSON; the turn was stopped. Last error: ${error.message}`);
      }
      corrections.ollama += 1;
      onEvent({ type: 'retract' });
      progress.push('tool call rejected by Ollama as invalid JSON; asked again');
      history.push({ role: 'system', content: OLLAMA_TOOL_CALL_JSON_ALERT });
      continue;
    }
    if (response.reasoning) reasoning += (reasoning ? '\n' : '') + response.reasoning;

    if (!response.toolCalls?.length) {
      const content = String(response.content ?? '');
      if (!content.trim()) {
        if (corrections.empty >= MAX_CORRECTIONS) {
          throw new AgentLimitError(`The model answered with nothing, ${corrections.empty + 1} times; the turn was stopped.`);
        }
        corrections.empty += 1;
        progress.push('empty response; asked for an answer');
        history.push({ role: 'system', content: EMPTY_RESPONSE_NUDGE });
        continue;
      }
      if (hasTextToolCall(content, schemas)) {
        if (corrections.text >= MAX_CORRECTIONS) {
          throw new AgentLimitError('The model kept writing tool calls as text instead of making them; nothing was executed, and the turn was stopped.');
        }
        corrections.text += 1;
        // What was streamed is not the answer: the screen drops it.
        onEvent({ type: 'retract' });
        progress.push('tool call written as text; asked to make it');
        history.push({ role: 'assistant', content });
        history.push({ role: 'system', content: TEXT_TOOL_CALL_NUDGE });
        continue;
      }
      history.push({ role: 'assistant', content });
      return { content, reasoning, progress, messages: history };
    }

    const truncated = stoppedAtLength(response);
    const alerts = [];
    const calls = [];
    for (const call of response.toolCalls) {
      const error = toolArgumentsJsonError(call.arguments);
      if (!error) {
        calls.push(call);
        continue;
      }
      const alert = malformedToolCallAlert(call.name, error, truncated);
      alerts.push(alert);
      onEvent({ type: 'tool_call', call });
      onEvent({ type: 'tool_result', call, result: alert, failed: true });
      progress.push(`${call.name}: ${truncated ? 'cut off at the output-token limit' : 'arguments not valid JSON'}; not executed`);
      countFailure(failures, call);
    }

    if (calls.length || response.content) {
      const turn = { role: 'assistant', content: response.content || '' };
      if (calls.length) turn.tool_calls = calls;
      history.push(turn);
    }
    if (response.content) {
      // Text that accompanies a tool call is narration, not the answer.
      progress.push(response.content);
      onEvent({ type: 'narration', text: response.content });
    }
    for (const call of calls) {
      signal?.throwIfAborted?.();
      onEvent({ type: 'tool_call', call });
      const { result, failed } = await executeCall(call, byName, approve, onEvent, signal);
      progress.push(`${call.name}: ${failed ? 'failed' : 'done'}`);
      onEvent({ type: 'tool_result', call, result, failed });
      history.push({ role: 'tool', tool_call_id: call.id, content: result });
      if (failed) countFailure(failures, call);
    }
    // After the results, so the batch's tool block stays contiguous.
    if (alerts.length) history.push({ role: 'system', content: alerts.join('\n\n') });
  }
  throw new AgentLimitError(`The model did not finish within ${maxSteps} steps; the turn was stopped.`);
}

function countFailure(failures, call) {
  const signature = `${call.name}\u0000${call.arguments}`;
  const count = (failures.get(signature) || 0) + 1;
  failures.set(signature, count);
  if (count >= MAX_REPEATED_FAILURES) {
    throw new AgentLimitError(
      `The model repeated the same failing call to ${call.name} ${count} times; the turn was stopped.`,
    );
  }
}

async function executeCall(call, byName, approve, onEvent, signal) {
  const tool = byName.get(call.name);
  if (!tool) {
    return { failed: true, result: `Error: there is no tool named "${call.name}". Available: ${[...byName.keys()].join(', ')}.` };
  }
  let args;
  try {
    args = JSON.parse(call.arguments || '{}');
    if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Error('not an object');
  } catch {
    return { failed: true, result: `Error: the arguments for ${call.name} are not a JSON object.` };
  }
  try {
    if (!tool.requiresApproval) return { failed: false, result: await tool.run(args, { signal }) };
    const change = await tool.prepare(args);
    onEvent({ type: 'approval_requested', call, change });
    const approved = await approve(change, call);
    onEvent({ type: 'approval_answered', call, change, approved });
    if (!approved) return { failed: false, result: 'The user declined this change. Do not retry it unless asked.' };
    return { failed: false, result: await tool.commit(change) };
  } catch (error) {
    if (error?.name === 'AbortError' || signal?.aborted) throw signal?.reason ?? error;
    const known = error instanceof ToolInputError
      || ['DriveConflictError', 'DriveError', 'WebError'].includes(error?.name);
    return { failed: true, result: `Error: ${known ? error.message : `${error?.name || 'Error'}: ${error?.message}`}` };
  }
}
