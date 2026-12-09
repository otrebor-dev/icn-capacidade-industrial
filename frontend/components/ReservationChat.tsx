"use client";

import { MessageCircle, Send } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { inputClass } from "@/components/ui";
import { useApi, type ReservationChatMessage as ChatMessage } from "@/lib/api";

export function ReservationChat({
  reservationId,
  role,
}: {
  reservationId: string;
  role: "consumer" | "provider";
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadMessages = useCallback(async () => {
    try {
      const result = await api<ChatMessage[]>(`/reservations/${reservationId}/chat`);
      setMessages(result);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, [api, reservationId]);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    void loadMessages();
    const timer = window.setInterval(() => void loadMessages(), 5000);
    return () => window.clearInterval(timer);
  }, [loadMessages, open]);

  async function sendMessage(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = content.trim();
    if (!text || sending) return;

    setSending(true);
    setError(null);
    try {
      const message = await api<ChatMessage>(`/reservations/${reservationId}/chat`, {
        method: "POST",
        body: JSON.stringify({ content: text }),
      });
      setMessages((current) => [...current, message].slice(-100));
      setContent("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSending(false);
    }
  }

  const title = role === "consumer" ? "Conversa com fornecedor" : "Conversa com consumidor";

  return (
    <section className="mt-3 rounded-lg border border-slate-200">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm font-semibold text-blue-700 hover:bg-slate-50"
      >
        <MessageCircle className="h-4 w-4" />
        {title}
        {messages.length > 0 && <span className="rounded-full bg-blue-50 px-2 py-0.5 text-xs">{messages.length}</span>}
      </button>
      {open && (
        <div className="border-t border-slate-200 p-3">
          <div className="mb-3 max-h-64 space-y-2 overflow-y-auto" aria-live="polite">
            {loading && messages.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">Carregando conversa…</p>
            ) : messages.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">Ainda não há mensagens. Inicie a conversa.</p>
            ) : (
              messages.map((message) => {
                const own = message.sender_role === role;
                return (
                  <div key={message.message_id} className={`flex ${own ? "justify-end" : "justify-start"}`}>
                    <div className={`max-w-[85%] rounded-lg px-3 py-2 ${own ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-800"}`}>
                      <div className={`mb-1 text-[10px] font-semibold ${own ? "text-blue-100" : "text-slate-500"}`}>
                        {own ? "Você" : role === "consumer" ? "Fornecedor" : "Consumidor"}
                      </div>
                      <p className="whitespace-pre-wrap break-words text-sm">{message.content}</p>
                      <time className={`mt-1 block text-right text-[10px] ${own ? "text-blue-100" : "text-slate-500"}`}>
                        {new Date(message.created_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}
                      </time>
                    </div>
                  </div>
                );
              })
            )}
          </div>
          {error && <p role="alert" className="mb-2 text-xs text-red-700">{error}</p>}
          <form onSubmit={sendMessage} className="flex items-end gap-2">
            <textarea
              value={content}
              onChange={(event) => setContent(event.target.value.slice(0, 2000))}
              maxLength={2000}
              rows={2}
              placeholder="Escreva uma mensagem…"
              aria-label={title}
              className={`${inputClass} resize-y`}
            />
            <button
              type="submit"
              disabled={!content.trim() || sending}
              aria-label="Enviar mensagem"
              className="inline-flex h-10 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-3 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-blue-300"
            >
              <Send className="h-4 w-4" />
              <span className="hidden sm:inline">{sending ? "Enviando" : "Enviar"}</span>
            </button>
          </form>
          <p className="mt-1 text-right text-[10px] text-slate-400">{content.length}/2000</p>
        </div>
      )}
    </section>
  );
}
