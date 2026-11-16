// Test de charge k6 (module 13.4) : k6 run -e API_URL=https://... -e VUS=20 load/shopassist.js
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Trend } from 'k6/metrics';

const answerTime = new Trend('shopassist_answer_ms', true);
const API = __ENV.API_URL || 'http://localhost:8080';
const QUESTIONS = [
  ['C001', 'Où en est ma commande CMD-100001 ?'],
  ['C001', 'Quelle est la politique de retour ?'],
  ['C003', 'Le bracelet cuir est-il en stock ?'],
  ['C004', 'Quels sont les délais de livraison en Belgique ?'],
  ['C002', 'Je veux être remboursé de la commande CMD-100003'],
];

export const options = {
  scenarios: {
    montee: { executor: 'ramping-vus', stages: [
      { duration: '1m', target: Number(__ENV.VUS || 20) },
      { duration: '3m', target: Number(__ENV.VUS || 20) },
      { duration: '30s', target: 0 } ] },
  },
  thresholds: {
    http_req_failed: ['rate<0.02'],
    shopassist_answer_ms: ['p(95)<8000'],
  },
};

export default function () {
  const [customer, message] = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];
  const r = http.post(`${API}/chat/sync`, JSON.stringify({ customer_id: customer, message }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '60s' });
  answerTime.add(r.timings.duration);
  check(r, { 'statut 200': (x) => x.status === 200, 'réponse non vide': (x) => (x.json('answer') || '').length > 0 });
  sleep(1 + Math.random() * 2);
}
