// Accès à l'API ShopAssist. Les backends sont lus dans /config.json (écrit au déploiement), sinon VITE_API_URL.
export type Backends = Record<string, string>;
export type TraceStep = { step: string; agent?: string; ok?: boolean; [k: string]: unknown };
export type Turn = { thread_id: string; intent?: string; answer: string; trace: TraceStep[]; latency_ms: number;
  cloud: string; pending_approval: boolean; cost_eur?: number | null };

// Module 5.1 : orchestrateur AWS en JWT. config.json peut décrire l'annuaire Cognito des clients ; la Console
// connecte alors le client de démo choisi (mot de passe des clients de test demandé une fois, gardé en mémoire).
export type Cognito = { region: string; clientId: string };
const USERS: Record<string, string> = { C001: "sarah", C002: "karim", OPS: "ops" };
let password: string | null = null;
const tokens: Record<string, { value: string; expires: number }> = {};

export async function loadCognito(): Promise<Cognito | null> {
  try {
    const r = await fetch("/config.json");
    if (r.ok) return ((await r.json()).cognito as Cognito) ?? null;
  } catch { /* pas de configuration : pas de connexion */ }
  return null;
}

// Jeton d'accès Cognito du client de démo (InitiateAuth USER_PASSWORD_AUTH, client « console » sans secret).
export async function customerToken(cognito: Cognito, customer: string): Promise<string | undefined> {
  const user = USERS[customer];
  if (!user) return undefined;
  const cached = tokens[customer];
  if (cached && cached.expires > Date.now()) return cached.value;
  password ??= window.prompt("Mot de passe des clients de test (TEST_PASSWORD du .env)") ?? "";
  const r = await fetch(`https://cognito-idp.${cognito.region}.amazonaws.com/`, {
    method: "POST",
    headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth" },
    body: JSON.stringify({ AuthFlow: "USER_PASSWORD_AUTH", ClientId: cognito.clientId,
      AuthParameters: { USERNAME: user, PASSWORD: password } }),
  });
  if (!r.ok) { password = null; throw new Error("Connexion Cognito refusée"); }
  const auth = (await r.json()).AuthenticationResult;
  tokens[customer] = { value: auth.AccessToken, expires: Date.now() + (auth.ExpiresIn - 60) * 1000 };
  return auth.AccessToken;
}

export async function loadBackends(): Promise<Backends> {
  try {
    const r = await fetch("/config.json");
    if (r.ok) return (await r.json()).backends as Backends;
  } catch { /* configuration absente : mode développement */ }
  // VITE_BACKEND=aws : Console de développement branchée sur un tunnel vers un cloud (make aws-tunnel-console).
  const named = import.meta.env.VITE_BACKEND as string | undefined;
  if (named) return { [named]: import.meta.env.VITE_API_URL ?? "http://localhost:8080" };
  return { local: import.meta.env.VITE_API_URL ?? "http://localhost:8080",
    "local-naif": import.meta.env.VITE_API_URL_NAIVE ?? "http://localhost:8081" };
}

// Libellés du sélecteur de backend (les autres s'affichent tels quels).
export const BACKEND_LABELS: Record<string, string> = { local: "Local", "local-naif": "Local · naïf" };

// Coût d'un tour : « 0,0012 € », ou « coût : n/a » quand l'API ne le suit pas (version naïve, orchestrateur distant).
export function formatCost(cost: number | null | undefined): string {
  if (cost === null || cost === undefined) return "coût : n/a";
  return cost.toLocaleString("fr-FR", { minimumFractionDigits: 4, maximumFractionDigits: 4 }) + " €";
}

export class Api {
  constructor(public base: string, public cognito: Cognito | null = null) {}
  private url(p: string) { return this.base.replace(/\/$/, "") + p; }
  // En-tête Authorization du client (JWT) quand la Console est branchée sur un orchestrateur protégé par Cognito.
  private async auth(customer?: string): Promise<Record<string, string>> {
    if (!this.cognito || !customer) return {};
    const token = await customerToken(this.cognito, customer);
    return token ? { Authorization: `Bearer ${token}` } : {};
  }
  async get<T>(p: string): Promise<T> { const r = await fetch(this.url(p)); if (!r.ok) throw new Error(await r.text()); return r.json(); }
  async post<T>(p: string, body?: unknown, customer?: string): Promise<T> {
    const r = await fetch(this.url(p), { method: "POST", headers: { "Content-Type": "application/json", ...(await this.auth(customer)) },
      body: body === undefined ? undefined : JSON.stringify(body) });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  }
  // Conversation en streaming (SSE sur POST) : onTrace reçoit chaque étape, la promesse renvoie le tour complet.
  async chat(customer_id: string, message: string, thread_id: string | undefined, onTrace: (s: TraceStep) => void): Promise<Turn> {
    const r = await fetch(this.url("/chat"), { method: "POST", headers: { "Content-Type": "application/json", ...(await this.auth(customer_id)) },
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
