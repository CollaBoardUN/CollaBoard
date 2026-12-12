import http from 'k6/http';
import { sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

const pixelsAttempts = new Counter('r3_pixels_attempts');
const pixelsAdmitted = new Counter('r3_pixels_admitted');
const pixelsLatency = new Trend('r3_pixels_ms', true);
const chatAttempts = new Counter('r3_chat_attempts');
const chatAdmitted = new Counter('r3_chat_admitted');
const chatLatency = new Trend('r3_chat_ms', true);
const warm = __ENV.R3_PHASE === 'warmup';
const duration = warm ? '15s' : '60s';
const url = __ENV.R3_BASE_URL;
const run = __ENV.R3_RUN_ID;

export function optionsFor(services) {
  const scenarios = {};
  const thresholds = {};
  for (const service of services) {
    scenarios[service] = {
      executor: 'constant-vus', exec: service,
      vus: Number(__ENV[service === 'pixels' ? 'R3_PIXELS_VUS' : 'R3_CHAT_VUS'] || 1),
      duration, gracefulStop: '10s',
    };
    thresholds[`r3_${service}_ms`] = [`p(95)<${service === 'pixels' ? 1000 : 2000}`];
  }
  return { scenarios, thresholds, discardResponseBodies: true,
    summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)'] };
}

export function setupFor(needsChat) {
  if (!url?.startsWith('https://') || !/^[A-Za-z0-9-]{8,26}$/.test(run || '')) {
    throw Error('Se requiere un origen TLS y un identificador de fixture');
  }
  if (needsChat && (!__ENV.R3_CHAT_BOARD || !__ENV.R3_CHAT_TOKEN)) {
    throw Error('Chat requiere un tablero sintético y un token');
  }
  if (http.get(`${url}/healthz`, { timeout: '5s', redirects: 0 }).status !== 200) {
    throw Error('El reverse proxy TLS no responde');
  }
}

function begin(service) {
  const seq = exec.scenario.iterationInTest;
  if (seq === 0) {
    console.log(JSON.stringify({ run, service, started: exec.scenario.startTime }));
  }
  if (exec.vu.iterationInScenario === 0) sleep(((exec.vu.idInTest - 1) % 100) / 100);
  return { run, service, seq, sent: Date.now() };
}

function send(path, body, fields, metrics, headers) {
  const response = http.post(`${url}${path}`, JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json', 'X-Request-ID': `${run}-${fields.service}-${fields.seq}`, ...headers },
    redirects: 0, timeout: '8s',
    tags: { name: fields.service },
  });
  const received = Date.now();
  metrics[0].add(1, { status: String(response.status) });
  if (response.status === 200 || (fields.service === 'chat' && response.status === 201)) metrics[1].add(1);
  metrics[2].add(response.timings.duration);
  console.log(JSON.stringify({ ...fields, received, status: response.status, latency_ms: response.timings.duration }));
}

export function pixels() {
  const event = begin('pixels');
  const cell = (warm ? 30000 : 0) + event.seq;
  if (cell >= (warm ? 40000 : 30000)) exec.test.abort('Se agotaron las coordenadas de Pixels');
  const x = cell % 200;
  const y = Math.floor(cell / 200);
  const color = event.seq % 2 === 0 ? '#EF4444' : '#0EA5E9';
  const user = `${run}-vu-${exec.vu.idInTest}`;
  send('/api/pixels/place', { x, y, color, user_id: user }, { ...event, x, y, color, user },
    [pixelsAttempts, pixelsAdmitted, pixelsLatency], {});
  sleep(5);
}

export function chat() {
  const event = begin('chat');
  const message = `${run}-${event.seq}`;
  send(`/api/chat/boards/${__ENV.R3_CHAT_BOARD}/messages`, { text: 'R3 fixture', client_message_id: message },
    { ...event, message }, [chatAttempts, chatAdmitted, chatLatency],
    { Authorization: `Bearer ${__ENV.R3_CHAT_TOKEN}` });
  sleep(1);
}
