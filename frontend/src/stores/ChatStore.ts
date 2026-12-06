import { makeAutoObservable, runInAction } from 'mobx';

import { ChatApiError, sendChatMessage } from '@/api';
import type { ChatMessage } from '@/api';
import type { ChatDetail, ChatSummary, savedChats } from '@/api/chats';

export interface UiChatMessage extends ChatMessage {
  id: string;
}

export type SendChatFn = (
  messages: ChatMessage[],
  onDelta: (text: string) => void,
) => Promise<ChatMessage>;

export class ChatStore {
  messages: UiChatMessage[] = [];
  pendingMessage: UiChatMessage | null = null;
  /** The assistant's answer received so far, while it is still streaming. */
  pendingReply = '';
  input = '';
  isLoading = false;
  isNavigating = false;
  error: string | null = null;
  navigationError: string | null = null;
  chats: ChatSummary[] = [];
  activeChatId: string | null = null;

  private sequence = 0;
  private draftId: string | null = null;
  private failedTurn: { id: string; content: string } | null = null;

  constructor(
    private readonly sendChat: SendChatFn = sendChatMessage,
    private readonly storage?: typeof savedChats,
    private readonly onUnauthorized?: () => void,
  ) {
    makeAutoObservable<ChatStore, 'sendChat' | 'storage' | 'onUnauthorized' | 'sequence'>(
      this,
      { sendChat: false, storage: false, onUnauthorized: false, sequence: false },
      { autoBind: true },
    );
  }

  get visibleMessages(): UiChatMessage[] {
    if (!this.pendingMessage) return this.messages;
    const reply: UiChatMessage[] = this.pendingReply
      ? [{ id: 'pending-reply', role: 'assistant', content: this.pendingReply }]
      : [];
    return [...this.messages, this.pendingMessage, ...reply];
  }

  get busy(): boolean {
    return this.isLoading || this.isNavigating;
  }

  get canSubmit(): boolean {
    return !this.busy && this.input.trim().length > 0;
  }

  setInput(value: string): void {
    this.input = value;
  }

  async loadChats(): Promise<void> {
    await this.navigate(async (storage) => {
      const chats = await storage.list();
      const active = chats.find((chat) => chat.id === this.activeChatId);
      runInAction(() => {
        this.chats = chats;
        if (this.activeChatId && !active) {
          this.activeChatId = null;
          this.messages = [];
          this.clearDraft();
        }
      });
      const next = active ?? chats[0];
      if (!next || (!active && this.input)) return;
      const detail = await storage.get(next.id);
      runInAction(() => {
        if (active) {
          this.messages = detail.messages;
        } else {
          this.openChat(detail);
        }
      });
    });
  }

  async selectChat(id: string): Promise<void> {
    if (id === this.activeChatId) return;
    await this.navigate(async (storage) => {
      const detail = await storage.get(id);
      runInAction(() => this.openChat(detail));
    });
  }

  startNewChat(): void {
    if (this.busy) return;
    this.clearDraft();
    this.navigationError = null;
    this.activeChatId = null;
    this.messages = [];
  }

  async renameChat(id: string, title: string): Promise<void> {
    await this.navigate(async (storage) => {
      const chat = await storage.rename(id, title);
      runInAction(() => this.updateChat(chat));
    });
  }

  async deleteChat(id: string): Promise<void> {
    await this.navigate(async (storage) => {
      await storage.delete(id);
      runInAction(() => {
        this.chats = this.chats.filter((chat) => chat.id !== id);
        if (id === this.activeChatId) {
          this.clearDraft();
          this.activeChatId = null;
          this.messages = [];
        }
      });
    });
  }

  async sendMessage(): Promise<void> {
    if (!this.canSubmit) return;

    const content = this.input.trim();
    const turnId =
      this.failedTurn?.content === content
        ? this.failedTurn.id
        : this.storage
          ? crypto.randomUUID()
          : this.nextId();
    const userMessage: UiChatMessage = { id: turnId, role: 'user', content };

    this.pendingMessage = userMessage;
    this.input = '';
    this.error = null;
    this.isLoading = true;

    try {
      if (this.storage) {
        const chatId = await this.ensureChat(this.storage);
        const detail = await this.storage.send(
          chatId,
          turnId,
          content,
          this.messages.length / 2,
          this.appendReply,
        );
        runInAction(() => {
          this.messages.push(...detail.messages);
          this.updateChat(detail.chat);
        });
      } else {
        const history = [...this.messages, userMessage].map(({ role, content }) => ({
          role,
          content,
        }));
        const reply = await this.sendChat(history, this.appendReply);
        runInAction(() => this.messages.push(userMessage, { ...reply, id: this.nextId() }));
      }
      runInAction(() => { this.failedTurn = null; });
    } catch (err) {
      runInAction(() => {
        this.failedTurn = { id: turnId, content };
        this.input = content;
        this.error = this.describeError(err, 'Не удалось получить ответ. Попробуйте ещё раз.');
      });
    } finally {
      runInAction(() => {
        this.pendingMessage = null;
        this.pendingReply = '';
        this.isLoading = false;
      });
    }
  }

  private appendReply(text: string): void {
    this.pendingReply += text;
  }

  private async ensureChat(storage: typeof savedChats): Promise<string> {
    if (this.activeChatId) return this.activeChatId;
    const id = this.draftId ?? crypto.randomUUID();
    runInAction(() => { this.draftId = id; });
    const chat = await storage.create(id);
    runInAction(() => {
      this.activeChatId = chat.id;
      this.updateChat(chat);
    });
    return chat.id;
  }

  private async navigate(action: (storage: typeof savedChats) => Promise<void>): Promise<void> {
    if (!this.storage || this.busy) return;
    this.isNavigating = true;
    this.navigationError = null;
    try {
      await action(this.storage);
    } catch (err) {
      runInAction(() => {
        this.navigationError = this.describeError(err, 'Не удалось загрузить или изменить чат.');
      });
    } finally {
      runInAction(() => { this.isNavigating = false; });
    }
  }

  private openChat(detail: ChatDetail): void {
    this.clearDraft();
    this.activeChatId = detail.chat.id;
    this.messages = detail.messages;
    this.updateChat(detail.chat);
  }

  private updateChat(chat: ChatSummary): void {
    this.chats = [chat, ...this.chats.filter((item) => item.id !== chat.id)].sort(
      (a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at),
    );
  }

  private clearDraft(): void {
    this.input = '';
    this.error = null;
    this.failedTurn = null;
    this.draftId = null;
  }

  private describeError(error: unknown, fallback: string): string {
    if (error instanceof ChatApiError && error.status === 401) this.onUnauthorized?.();
    return error instanceof Error && error.message.trim() ? error.message : fallback;
  }

  private nextId(): string {
    this.sequence += 1;
    return `msg-${this.sequence}`;
  }
}
