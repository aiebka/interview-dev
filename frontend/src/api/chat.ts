import { ChatApiError, streamRequest } from './http';

export type ChatRole = 'user' | 'assistant';

export interface ChatMessage {
  role: ChatRole;
  content: string;
}

export interface ChatRequestPayload {
  messages: ChatMessage[];
}

export interface ChatResponsePayload {
  message: ChatMessage;
}

export async function sendChatMessage(
  messages: ChatMessage[],
  onDelta: (text: string) => void,
): Promise<ChatMessage> {
  const payload: ChatRequestPayload = { messages };
  const parsed = await streamRequest<Partial<ChatResponsePayload> | null>(
    '/api/chat/stream',
    payload,
    onDelta,
  );
  const reply = parsed?.message;
  if (
    !reply ||
    reply.role !== 'assistant' ||
    typeof reply.content !== 'string' ||
    !reply.content.trim()
  ) {
    throw new ChatApiError('Получен некорректный ответ от сервера.');
  }

  return {
    role: 'assistant',
    content: reply.content,
  };
}
