/**
 * What a provider error means, for the errors whose text alone misleads — the
 * desktop's `agent_stdin._friendly_llm_error` cases that apply to the phone.
 */
export function providerErrorHint(text) {
  const message = String(text || '');
  if (/system message must be at the beginning/i.test(message)) {
    return "This model's chat template accepts one system message, at the start. The app adds another only to correct the model mid-turn (an empty answer, or a tool call written as text), so this model needed a correction it cannot take; try the question again or choose another model for this chat.";
  }
  const budget = /prompt is too long:\s*(\d+)\s*tokens?\s*>\s*(\d+)\s*maximum/i.exec(message);
  if (budget) {
    return `The server caps a request at ${budget[2]} tokens (its own budget, which can be far below the model's advertised window), and this one needs ${budget[1]}. Raise the server's budget, or continue in a new chat, which sends less history.`;
  }
  return '';
}

export class ProviderError extends Error {
  constructor(message, { status = 0, provider = '' } = {}) {
    super(message);
    this.name = 'ProviderError';
    this.status = status;
    this.provider = provider;
  }

  static async fromResponse(response, provider) {
    let detail = '';
    try {
      const text = await response.text();
      try {
        const payload = JSON.parse(text);
        detail = payload?.error?.message || payload?.error || payload?.message || text;
      } catch {
        detail = text;
      }
    } catch {
      detail = '';
    }
    let summary = typeof detail === 'string' ? detail.slice(0, 500) : JSON.stringify(detail).slice(0, 500);
    if (/^\s*<(!doctype|html)/i.test(summary)) {
      // A web page instead of an API error: a gateway or filter in front of the
      // API answered, not the API itself. Its markup tells the user nothing.
      summary = 'the request was refused before it reached the API (a web page came back instead of an API error)';
    }
    const hint = providerErrorHint(summary);
    return new ProviderError(
      `The model provider answered HTTP ${response.status}${summary ? `: ${summary}` : '.'}${hint ? ` ${hint}` : ''}`,
      { status: response.status, provider },
    );
  }
}

/** The run hit a bound that keeps a misbehaving model from looping forever. */
export class AgentLimitError extends Error {
  constructor(message) {
    super(message);
    this.name = 'AgentLimitError';
  }
}

/** A web tool could not do what it was asked: not set up, or the site or API refused. */
export class WebError extends Error {
  constructor(message) {
    super(message);
    this.name = 'WebError';
  }
}
