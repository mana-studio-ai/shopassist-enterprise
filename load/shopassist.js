// Test de charge d'agents (module 16.4) : make load-test [API_URL=…] [VUS=10] [HOLD=2m]
// Une itération = une conversation de deux tours (même fil), pas une requête isolée : chaque tour déclenche le
// routeur, un ou plusieurs agents, des outils, et coûte des tokens. Montée progressive, palier, descente.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const answerTime = new Trend('shopassist_answer_ms', true);
const degraded = new Counter('shopassist_degraded');
const API = __ENV.API_URL || 'http://localhost:8080';
const CONVERSATIONS = [
  ['C001', 'Où en est ma commande CMD-100001 ?', 'Et quand sera-t-elle livrée ?'],
  ['C001', 'Quelle est la politique de retour ?', 'Et pour un client premium ?'],
  ['C002', 'Où en est ma commande CMD-100002 ?', 'Le colis est-il en retard ?'],
  ['C003', 'Le bracelet cuir est-il en stock ?', 'Quels sont les délais de livraison ?'],
  ['C004', 'Quels sont les délais de livraison en Belgique ?', 'Et les frais ?'],
];
const DEGRADED = ['momentanément indisponible', 'traitera sous 24 heures', 'transmise à un conseiller'];

export const options = {
  scenarios: {
    montee: { executor: 'ramping-vus', stages: [
      { duration: __ENV.RAMP || '1m', target: Number(__ENV.VUS || 10) },
      { duration: __ENV.HOLD || '2m', target: Number(__ENV.VUS || 10) },
      { duration: '20s', target: 0 } ] },
  },
  thresholds: {
    http_req_failed: ['rate<0.02'],
    shopassist_answer_ms: ['p(95)<15000'],
    shopassist_degraded: ['count<5'],
  },
};

function turn(customer, message, thread) {
  const r = http.post(`${API}/chat/sync`, JSON.stringify({ customer_id: customer, message, thread_id: thread }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '120s' });
  answerTime.add(r.timings.duration);
  const answer = r.status === 200 ? (r.json('answer') || '') : '';
  if (DEGRADED.some((d) => answer.includes(d))) degraded.add(1);
  check(r, { 'statut 200': (x) => x.status === 200, 'réponse non vide': () => answer.length > 0 });
}

export default function () {
  const [customer, first, followUp] = CONVERSATIONS[Math.floor(Math.random() * CONVERSATIONS.length)];
  const thread = `k6-${__VU}-${__ITER}`;
  turn(customer, first, thread);
  sleep(2 + Math.random() * 3);          // temps de lecture du client
  turn(customer, followUp, thread);
  sleep(2 + Math.random() * 3);
}
