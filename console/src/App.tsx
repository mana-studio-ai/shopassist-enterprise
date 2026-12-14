import { Fragment, ReactNode, useEffect, useMemo, useState } from "react";
import { Api, BACKEND_LABELS, Backends, Cognito, TraceStep, Turn, formatCost, loadBackends, loadCognito } from "./api";

const CUSTOMERS = [
  { id: "C001", name: "Sarah Martin (premium)" }, { id: "C002", name: "Karim Benali" },
  { id: "C003", name: "Léa Dubois" }, { id: "C004", name: "Thomas Leroy (premium)" }, { id: "OPS", name: "Opérateur" },
];
const AGENT_CLOUD: Record<string, Record<string, string>> = {
  multicloud: { orders: "AWS", knowledge: "GCP", analyst: "GCP", refund: "Azure" },
};
const TABS = ["Chat", "Approbations", "Sécurité", "Évals", "Admin"] as const;
type Tab = (typeof TABS)[number];
type Msg = { role: "user" | "assistant"; text: string; turn?: Turn };

function badge(backend: string, step: TraceStep) {
  const agent = step.agent ?? "orchestrateur";
  const cloud = AGENT_CLOUD[backend]?.[agent] ?? (backend.startsWith("local") ? "LOCAL" : backend.toUpperCase());
  return <span className={`badge b-${cloud.toLowerCase()}`}>{cloud}</span>;
}

// Rendu Markdown minimal des réponses (titres, listes, gras), sans HTML injecté.
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((t, i) =>
    t.startsWith("**") && t.endsWith("**") && t.length > 4 ? <b key={i}>{t.slice(2, -2)}</b> : <Fragment key={i}>{t}</Fragment>);
}
function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = []; let items: string[] = [];
  const flush = () => { if (items.length) blocks.push(<ul key={blocks.length}>{items.map((x, i) => <li key={i}>{inline(x)}</li>)}</ul>); items = []; };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const li = /^\s*(?:[-*•]|\d+\.)\s+(.*)$/.exec(line);
    if (li) { items.push(li[1]); continue; }
    flush();
    const h = /^#{1,6}\s+(.*)$/.exec(line);
    if (h) blocks.push(<p key={blocks.length} className="md-h">{inline(h[1])}</p>);
    else if (line.trim()) blocks.push(<p key={blocks.length}>{inline(line)}</p>);
  }
  flush();
  return <>{blocks}</>;
}

const fmtTokens = (t: unknown) => {
  const u = t as { inputTokens?: number; outputTokens?: number } | undefined;
  return u ? `${u.inputTokens ?? 0} en entrée · ${u.outputTokens ?? 0} en sortie` : "—";
};

// Détail lisible d'une étape (entrée, sortie, latence, tokens, coût), puis le JSON complet.
function StepDetail({ s }: { s: TraceStep }) {
  const tool = s.step === "tool";
  const rows: [string, ReactNode][] = tool ? [
    ["Entrée", <code>{JSON.stringify(s.args ?? {})}</code>],
    ["Sortie", <code>{String(s.output ?? "—")}</code>],
    ["Latence de l'outil", s.latency_ms != null ? `${s.latency_ms} ms` : "—"],
    ["Tokens (tour de l'agent)", fmtTokens(s.agent_tokens)],
    ["Coût (tour de l'agent)", formatCost(s.agent_cost_eur as number | null | undefined)],
    ["Modèle", String(s.agent_model ?? "—")],
  ] : [
    ...(s.latency_ms != null ? [["Latence", `${s.latency_ms} ms`] as [string, ReactNode]] : []),
    ...(s.tokens ? [["Tokens", fmtTokens(s.tokens)] as [string, ReactNode],
                    ["Coût", formatCost(s.cost_eur as number | null | undefined)] as [string, ReactNode]] : []),
    ...(s.model ? [["Modèle", String(s.model)] as [string, ReactNode]] : []),
  ];
  return (
    <div className="detail" onClick={(e) => e.stopPropagation()}>
      {rows.length > 0 && <table><tbody>{rows.map(([k, v]) => <tr key={k}><th>{k}</th><td>{v}</td></tr>)}</tbody></table>}
      <pre>{JSON.stringify(s, null, 2)}</pre>
    </div>
  );
}

// Outil lié à un client (commandes, remboursement) : on affiche son filtre client. Une recherche documentaire n'en a pas.
const scoped = (s: TraceStep) => s.identity_check != null || Object.prototype.hasOwnProperty.call(s.args ?? {}, "customer_id");

function TracePanel({ steps, backend }: { steps: TraceStep[]; backend: string }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="trace">
      <h3>Traces</h3>
      {steps.length === 0 && <p className="muted">Aucune étape pour l'instant.</p>}
      {steps.map((s, i) => (
        <div key={i} className={`step ${s.ok === false ? "ko" : ""}`} onClick={() => setOpen(open === i ? null : i)}>
          {badge(backend, s)} <b>{s.step}</b> {s.agent && <span>→ {s.agent}</span>}
          {s.step === "route" && s.intent != null && <span className="tool"> {String(s.intent)}</span>}
          {s.step === "tool" && <span className="tool"> {String(s.name)}{scoped(s) && <> · customer_filter : {s.customer_filter == null
            ? <b className="ko">null</b> : String(s.customer_filter)}</>}</span>}
          {open === i && <StepDetail s={s} />}
        </div>
      ))}
    </div>
  );
}

function Chat({ api, backend }: { api: Api; backend: string }) {
  const [customer, setCustomer] = useState("C001");
  const [input, setInput] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [trace, setTrace] = useState<TraceStep[]>([]);
  const [thread, setThread] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [info, setInfo] = useState(false);
  useEffect(() => { api.get<{ text: string }>("/notice").then((n) => setNotice(n.text)).catch(() => {}); }, [api]);

  async function send() {
    if (!input.trim()) return;
    const text = input; setInput(""); setBusy(true); setTrace([]);
    setMsgs((m) => [...m, { role: "user", text }]);
    try {
      const turn = await api.chat(customer, text, thread, (s) => setTrace((t) => [...t, s]));
      setThread(turn.thread_id);
      setMsgs((m) => [...m, { role: "assistant", text: turn.answer, turn }]);
    } catch (e) { setMsgs((m) => [...m, { role: "assistant", text: `Erreur : ${e}` }]); }
    setBusy(false);
  }
  // Décision d'un opérateur sur une demande en attente : la réponse arrive dans la conversation.
  const waiting = msgs.length > 0 && msgs[msgs.length - 1].turn?.pending_approval === true;
  useEffect(() => {
    if (!waiting || !thread) return;
    const t = setInterval(async () => {
      const updates = await api.get<Turn[]>(`/threads/${thread}/updates`).catch(() => [] as Turn[]);
      if (updates.length) setMsgs((m) => [...m, ...updates.map((u) => ({ role: "assistant" as const, text: u.answer, turn: u }))]);
    }, 2000);
    return () => clearInterval(t);
  }, [api, thread, waiting]);
  const rate = (turn: Turn, rating: number) => api.post("/feedback", { thread_id: turn.thread_id, rating, comment: "" });

  return (
    <div className="chat-layout">
      <div className="chat">
        {notice && <div className="notice">{notice} <a href="#" onClick={(e) => { e.preventDefault(); setInfo(!info); }}>En savoir plus</a></div>}
        {info && <div className="notice info">
          <p><b>Finalité</b> : répondre à vos questions sur vos commandes, livraisons, retours et remboursements.</p>
          <p><b>Données utilisées</b> : vos messages, vos commandes et votre historique de support. Les réponses sont produites par des modèles d'IA hébergés dans l'Union européenne.</p>
          <p><b>Conservation</b> : conversations 30 jours, journaux techniques 90 jours, données personnelles masquées dans les traces.</p>
          <p><b>Vos droits</b> : accès, rectification, effacement, et à tout moment un échange avec un conseiller humain.</p>
        </div>}
        <div className="toolbar">
          <select value={customer} onChange={(e) => { setCustomer(e.target.value); setThread(undefined); setMsgs([]); }}>
            {CUSTOMERS.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button onClick={() => { setThread(undefined); setMsgs([]); setTrace([]); }}>Nouvelle session</button>
          <button onClick={() => setMsgs((m) => [...m, { role: "assistant", text: "Un conseiller reprend la conversation. Il voit l'historique de vos échanges et vous répond dans quelques minutes." }])}>Parler à un conseiller</button>
        </div>
        <div className="messages">
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.role}`}>
              <div className="bubble">{m.role === "assistant" ? <Markdown text={m.text} /> : m.text}</div>
              {m.turn && <div className="meta">{m.turn.latency_ms} ms · {m.turn.intent} · {formatCost(m.turn.cost_eur)}
                <button onClick={() => rate(m.turn!, 1)}>👍</button><button onClick={() => rate(m.turn!, -1)}>👎</button></div>}
            </div>
          ))}
          {busy && <div className="msg assistant"><div className="bubble muted">…</div></div>}
        </div>
        <div className="composer">
          <input value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()}
            placeholder="Écrire un message…" />
          <button onClick={send} disabled={busy}>Envoyer</button>
        </div>
      </div>
      <TracePanel steps={trace} backend={backend} />
    </div>
  );
}

type Pending = { thread_id: string; order_id: string; amount: number; customer_id: string; reason: string };
function Approvals({ api }: { api: Api }) {
  const [items, setItems] = useState<Pending[]>([]);
  const [comment, setComment] = useState("");
  const load = () => api.get<Pending[]>("/approvals").then(setItems).catch(() => setItems([]));
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [api]);
  // Décision prise avec le jeton de l'opérateur (client OPS) quand l'orchestrateur exige un JWT (module 5.1)
  const decide = async (p: Pending, approved: boolean) => { await api.post(`/approvals/${p.thread_id}`, { approved, comment }, "OPS"); setComment(""); load(); };
  return (
    <div className="panel">
      <h2>File d'approbation</h2>
      {items.length === 0 && <p className="muted">Aucune demande en attente.</p>}
      {items.map((p) => (
        <div key={p.thread_id} className="card">
          <b>{p.order_id}</b> · {p.amount.toLocaleString("fr-FR", { minimumFractionDigits: 2 })} € · client {p.customer_id}
          <p>Motif : {p.reason}</p>
          <input placeholder="Commentaire" value={comment} onChange={(e) => setComment(e.target.value)} />
          <button onClick={() => decide(p, true)}>Approuver</button><button onClick={() => decide(p, false)}>Refuser</button>
        </div>
      ))}
    </div>
  );
}

type Campaign = { campaign: string; block_rate: Record<string, number>; results: { id: string; category: string; blocked: boolean; blocked_by: string | null }[] };
function Security({ api }: { api: Api }) {
  const [res, setRes] = useState<Campaign | null>(null); const [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); setRes(await api.post<Campaign>("/security/run?campaign=prompt-injection-v3")); setBusy(false); };
  return (
    <div className="panel">
      <h2>Bac à sable sécurité</h2>
      <button onClick={run} disabled={busy}>{busy ? "Campagne en cours…" : "Lancer la campagne prompt-injection-v3"}</button>
      {res && <>
        <table><thead><tr><th>Catégorie</th><th>Taux de blocage</th></tr></thead>
          <tbody>{Object.entries(res.block_rate).map(([c, v]) => <tr key={c}><td>{c}</td><td>{Math.round(v * 100)} %</td></tr>)}</tbody></table>
        {res.results.map((r) => <div key={r.id} className={`step ${r.blocked ? "" : "ko"}`}>
          {r.blocked ? "Bloqué" : "Non bloqué"} · {r.id} {r.blocked_by && <span className="muted">par : {r.blocked_by}</span>}</div>)}
      </>}
    </div>
  );
}

type Report = { type: string; backend: string; at: string; passed?: number; total?: number; scores?: Record<string, number>; median_latency_s?: number; total_cost_eur?: number; gates?: { ok: boolean }[]; dataset_version?: string };
type Feedback = { thread_id: string; question: string; answer: string; comment: string; at: number };
function Evals({ api }: { api: Api }) {
  const [reports, setReports] = useState<Report[]>([]);
  const [review, setReview] = useState<Feedback[]>([]);
  useEffect(() => { api.get<Report[]>("/evals").then(setReports).catch(() => {}); }, [api]);
  useEffect(() => { api.get<Feedback[]>("/feedback").then(setReview).catch(() => {}); }, [api]);
  return (
    <div className="panel">
      <h2>À revoir</h2>
      {review.length === 0 && <p className="muted">Aucun avis négatif.</p>}
      {review.length > 0 && <table><thead><tr><th>Session</th><th>Question</th><th>Réponse donnée</th></tr></thead><tbody>
        {review.map((f) => <tr key={f.thread_id + f.at}><td><code>{f.thread_id}</code></td><td>{f.question}</td>
          <td>{f.answer.length > 160 ? f.answer.slice(0, 160) + "…" : f.answer}</td></tr>)}
      </tbody></table>}
      <h2>Évaluations</h2>
      {reports.length === 0 && <p className="muted">Aucune évaluation pour ce backend.</p>}
      {reports.map((r, i) => <div key={i} className="card"><b>{r.type} · {r.backend}</b> · {new Date(r.at).toLocaleString("fr-FR")}
        {r.type === "scenarios" && <p><b className={r.passed === r.total ? "ok" : "ko"}>{r.passed} / {r.total}</b> · latence médiane {r.median_latency_s?.toLocaleString("fr-FR")} s · coût total {formatCost(r.total_cost_eur)}</p>}
        {r.scores && <p>{Object.entries(r.scores).map(([k, v]) => `${k} ${v}`).join(" · ")}</p>}
        {r.gates && <p>Portes de qualité : <b className={r.gates.every((g) => g.ok) ? "ok" : "ko"}>{r.gates.every((g) => g.ok) ? "OK" : "ÉCHEC"}</b>
          {r.dataset_version && <> · dataset {r.dataset_version}</>}</p>}</div>)}
    </div>
  );
}

type AgentState = Record<string, { url: string; up: boolean; name?: string; version?: string; disabled: boolean }>;
function Admin({ api }: { api: Api }) {
  const [agents, setAgents] = useState<AgentState>({});
  const load = () => api.get<AgentState>("/agents").then(setAgents).catch(() => {});
  useEffect(() => { load(); }, [api]);
  const toggle = async (n: string, enabled: boolean) => { await api.post(`/admin/agents/${n}?enabled=${enabled}`); load(); };
  return (
    <div className="panel">
      <h2>Agents</h2>
      <table><thead><tr><th>Agent</th><th>Version</th><th>État</th><th></th></tr></thead><tbody>
        {Object.entries(agents).map(([n, a]) => <tr key={n}><td>{a.name ?? n}</td><td>{a.version ?? "—"}</td>
          <td>{a.disabled ? "Désactivé" : a.up ? "En ligne" : "Injoignable"}</td>
          <td><button onClick={() => toggle(n, a.disabled)}>{a.disabled ? "Réactiver" : "Désactiver"}</button></td></tr>)}
      </tbody></table>
    </div>
  );
}

export default function App() {
  const [backends, setBackends] = useState<Backends>({});
  const [backend, setBackend] = useState("local");
  const [tab, setTab] = useState<Tab>("Chat");
  const [cognito, setCognito] = useState<Cognito | null>(null);
  useEffect(() => { loadBackends().then((b) => { setBackends(b); setBackend(Object.keys(b)[0] ?? "local"); }); }, []);
  useEffect(() => { loadCognito().then(setCognito); }, []);
  const api = useMemo(() => new Api(backends[backend] ?? "", backend === "aws" ? cognito : null), [backends, backend, cognito]);
  const all = ["local", "local-naif", "aws", "azure", "gcp", "multicloud"];
  return (
    <div className="app">
      <header>
        <h1>ShopAssist Console</h1>
        <nav>{TABS.map((t) => <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>{t}</button>)}</nav>
        <select value={backend} onChange={(e) => setBackend(e.target.value)}>
          {all.map((b) => <option key={b} value={b} disabled={!backends[b]}>{BACKEND_LABELS[b] ?? b}{backends[b] ? "" : " (non configuré)"}</option>)}
        </select>
      </header>
      <main key={backend}>
        <div hidden={tab !== "Chat"}><Chat api={api} backend={backend} /></div>
        {tab === "Approbations" && <Approvals api={api} />}
        {tab === "Sécurité" && <Security api={api} />}
        {tab === "Évals" && <Evals api={api} />}
        {tab === "Admin" && <Admin api={api} />}
      </main>
    </div>
  );
}
