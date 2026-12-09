/**
 * A native tool call whose arguments are not valid JSON never stays in the history.
 *
 * The desktop hit this with claude-haiku-5-5 through OpenCode Go: a whole
 * document written as one argument, the response cut off at the output-token
 * limit, and the call arriving as `{"path": "...", "title": "..."` with no
 * closing brace. Replayed in the history, it made the endpoint refuse every
 * later request ("function arguments must contain valid JSON").
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  runAgentTurn, toolArgumentsJsonError, stoppedAtLength, MAX_REPEATED_FAILURES,
} from '../loop.js';
import { AgentLimitError } from '../errors.js';

const CUT = '{"path": "out.md", "title": "Rivers"';

function scripted(responses) {
  const requests = [];
  const complete = async (request) => {
    requests.push(request.messages.map((m) => ({ ...m })));
    const next = responses.length > 1 ? responses.shift() : responses[0];
    return { content: '', reasoning: '', toolCalls: [], finishReason: 'stop', ...next };
  };
  complete.requests = requests;
  return complete;
}

function recordingTools() {
  const ran = [];
  const tool = (name) => ({
    name,
    description: name,
    parameters: { type: 'object', properties: {} },
    run: async (args) => { ran.push([name, args]); return `${name} done`; },
  });
  return { ran, tools: [tool('write_file'), tool('read_file')] };
}

const replayedArguments = (messages) => messages.flatMap((m) => (m.tool_calls || []).map((c) => c.arguments));
const allValid = (messages) => replayedArguments(messages).every((a) => !toolArgumentsJsonError(a));

test('text that does not decode is reported; valid JSON and empty text are not', () => {
  for (const bad of [CUT, '{"a": 1}{', 'not json']) assert.ok(toolArgumentsJsonError(bad));
  for (const ok of ['{"a": 1}', '{}', '', '   ', undefined]) assert.equal(toolArgumentsJsonError(ok), '');
});

test('both providers\' stop reasons for the token limit are recognized', () => {
  assert.equal(stoppedAtLength({ finishReason: 'length' }), true);
  assert.equal(stoppedAtLength({ finishReason: 'max_tokens' }), true);
  assert.equal(stoppedAtLength({ finishReason: 'tool_calls' }), false);
});

test('a call cut at the token limit is not run nor replayed, and the model is told to split it', async () => {
  const { ran, tools } = recordingTools();
  const complete = scripted([
    { content: 'Writing the file.', toolCalls: [{ id: 'c1', name: 'write_file', arguments: CUT }], finishReason: 'length' },
    { content: 'Written in sections.' },
  ]);
  const events = [];
  const result = await runAgentTurn({
    complete, messages: [{ role: 'user', content: 'q' }], tools, approve: async () => true,
    onEvent: (e) => events.push(e),
  });

  assert.equal(result.content, 'Written in sections.');
  assert.deepEqual(ran, []);
  const second = complete.requests[1];
  assert.ok(allValid(second));
  assert.deepEqual(second.at(-2), { role: 'assistant', content: 'Writing the file.' });
  assert.equal(second.at(-1).role, 'system');
  assert.match(second.at(-1).content, /write_file.*output-token limit/s);
  assert.ok(events.some((e) => e.type === 'tool_result' && e.failed && e.call.id === 'c1'));
});

test('without the token limit the alert names the JSON error, and no empty assistant turn is kept', async () => {
  const { tools } = recordingTools();
  const complete = scripted([
    { toolCalls: [{ id: 'c1', name: 'read_file', arguments: '{"path"' }] },
    { content: 'ok' },
  ]);
  await runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools, approve: async () => true });

  const second = complete.requests[1];
  assert.match(second.at(-1).content, /not valid JSON/);
  assert.doesNotMatch(second.at(-1).content, /output-token limit/);
  assert.ok(!second.some((m) => m.role === 'assistant'));
});

test('the valid calls of a batch run, and the alert comes after their results', async () => {
  const { ran, tools } = recordingTools();
  const complete = scripted([
    {
      toolCalls: [
        { id: 'c1', name: 'read_file', arguments: '{"path": "a"}' },
        { id: 'c2', name: 'write_file', arguments: CUT },
      ],
      finishReason: 'length',
    },
    { content: 'ok' },
  ]);
  await runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools, approve: async () => true });

  assert.deepEqual(ran, [['read_file', { path: 'a' }]]);
  const tail = complete.requests[1].slice(-3);
  assert.deepEqual(tail[0].tool_calls.map((c) => c.id), ['c1']);
  assert.equal(tail[1].role, 'tool');
  assert.equal(tail[1].tool_call_id, 'c1');
  assert.equal(tail[2].role, 'system');
  assert.match(tail[2].content, /write_file/);
});

test('the same call cut off again and again stops the turn', async () => {
  const { tools } = recordingTools();
  const complete = scripted([
    { toolCalls: [{ id: 'c1', name: 'write_file', arguments: CUT }], finishReason: 'length' },
  ]);
  await assert.rejects(
    runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools, approve: async () => true }),
    AgentLimitError,
  );
  assert.equal(complete.requests.length, MAX_REPEATED_FAILURES);
});
