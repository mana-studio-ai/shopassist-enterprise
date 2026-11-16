// Accès à l'API ShopAssist. Les backends sont lus dans /config.json (écrit au déploiement), sinon VITE_API_URL.
export type Backends = Record<string, string>;
export type TraceStep = { step: string; agent?: string; ok?: boolean; [k: string]: unknown };
export type Turn = { thread_id: string; intent?: string; answer: string; trace: TraceStep[]; latency_ms: number;
  cloud: string; pending_approval: boolean };

export async function loadBackends(): Promise<Backends> {
  try {
    const r = await fetch("/config.json");
    if (r.ok) return (await r.json()).backends as Backends;
  } catch { /* configuration absente : mode développement */ }
  return { local: import.meta.env.VITE_API_URL ?? "http://localhost:8080" };
}

export class Api {
  constructor(public base: string) {}
  private url(p: string) { return this.base.replace(/\/$/, "") + p; }
  async get<T>(p: string): Promise<T> { const r = await fetch(this.url(p)); if (!r.ok) throw new Error(await r.text()); return r.json(); }
  async post<T>(p: string, body?: unknown): Promise<T> {
    const r = await fetch(this.url(p), { method: "POST", headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body) });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  }
  // Conversation en streaming (SSE sur POST) : onTrace reçoit chaque étape, la promesse renvoie le tour complet.
  async chat(customer_id: string, message: string, thread_id: string | undefined, onTrace: (s: TraceStep) => void): Promise<Turn> {
    const r = await fetch(this.url("/chat"), { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customer_id, message, thread_id }) });
    const reader = r.body!.getReader(); const dec = new TextDecoder(); let buf = ""; let turn: Turn | null = null;
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      const events = buf.split(/\r?\n\r?\n/); buf = events.pop() ?? "";
      for (const ev of events) {
        const type = /event: (\w+)/.exec(ev)?.[1]; const data = /data: (.*)/s.exec(ev)?.[1];
        if (!type || !data) continue;
        if (type === "trace") onTrace(JSON.parse(data));
        if (type === "answer") turn = JSON.parse(data);
      }
    }
    if (!turn) throw new Error("Réponse incomplète de l'API");
    return turn;
  }
}
