import type { ChatMessage } from './chat';
import { apiRequest, jsonRequest, streamRequest } from './http';

export interface ChatSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface SavedMessage extends ChatMessage {
  id: string;
}

export interface ChatDetail {
  chat: ChatSummary;
  messages: SavedMessage[];
}

export const savedChats = {
  list: () => apiRequest<ChatSummary[]>('/api/chats'),
  create: (id: string) => apiRequest<ChatSummary>('/api/chats', jsonRequest('POST', { id })),
  get: (id: string) => apiRequest<ChatDetail>(`/api/chats/${id}`),
  rename: (id: string, title: string) =>
    apiRequest<ChatSummary>(`/api/chats/${id}`, jsonRequest('PATCH', { title })),
  delete: (id: string) => apiRequest<void>(`/api/chats/${id}`, { method: 'DELETE' }),
  // `after` is how many turns the client already has; the server returns only later ones.
  send: (
    chatId: string,
    id: string,
    content: string,
    after: number,
    onDelta: (text: string) => void,
  ) =>
    streamRequest<ChatDetail>(
      `/api/chats/${chatId}/messages/stream`,
      { id, content, after },
      onDelta,
    ),
};
