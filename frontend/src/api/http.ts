export class ChatApiError extends Error {
  constructor(
    message: string,
    public readonly status?: number,
    public readonly code?: string,
  ) {
    super(message);
    this.name = 'ChatApiError';
  }
}

const INTERRUPTED = 'Соединение прервалось до конца ответа. Попробуйте ещё раз.';

async function request(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, { ...init, credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new ChatApiError(
      'Не удалось подключиться к серверу. Проверьте, что backend запущен, и попробуйте снова.',
    );
  }
}

async function errorFrom(response: Response): Promise<ChatApiError> {
  const data: unknown = await response.json().catch(() => null);
  const record = data && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  const detail =
    record && typeof record.detail === 'string' && record.detail.trim()
      ? record.detail
      : 'Сервер временно недоступен. Попробуйте отправить сообщение ещё раз.';
  const code = record && typeof record.code === 'string' ? record.code : undefined;
  return new ChatApiError(detail, response.status, code);
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init);
  if (!response.ok) throw await errorFrom(response);
  return (await response.json().catch(() => null)) as T;
}

interface StreamEvent<T> {
  delta?: string;
  done?: T;
  error?: { detail?: string; code?: string };
}

/**
 * POST whose answer arrives as NDJSON: every `delta` line goes to `onDelta`,
 * the `done` line is the result, an `error` line or a cut-off stream is a ChatApiError.
 */
export async function streamRequest<T>(
  path: string,
  body: object,
  onDelta: (text: string) => void,
): Promise<T> {
  const response = await request(path, jsonRequest('POST', body));
  if (!response.ok || !response.body) throw await errorFrom(response);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      // A network chunk may end in the middle of a line or of a multi-byte character.
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        const event = JSON.parse(line) as StreamEvent<T>;
        if (event.delta) onDelta(event.delta);
        if (event.error) {
          throw new ChatApiError(event.error.detail || INTERRUPTED, undefined, event.error.code);
        }
        if (event.done !== undefined) return event.done;
      }
      if (done) break;
    }
  } catch (error) {
    throw error instanceof ChatApiError ? error : new ChatApiError(INTERRUPTED);
  }
  throw new ChatApiError(INTERRUPTED);
}

export function jsonRequest(method: 'POST' | 'PATCH', body: object): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}
