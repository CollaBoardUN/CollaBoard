import http from 'k6/http';
import exec from 'k6/execution';
import { sleep } from 'k6';

const mode = __ENV.R3_GATEWAY_PROBE || 'route';
const probes = {
  tls: ['/healthz', 200],
  hop: ['/api/r3-fixture-probe-not-routed', 404],
  route: ['/api/pixels/stats', 200],
};

export const options = {
  scenarios: { gateway: { executor: 'constant-vus', exec: 'probe',
    vus: Number(__ENV.R3_PIXELS_VUS || 1),
    duration: __ENV.R3_PHASE === 'warmup' ? '15s' : '60s', gracefulStop: '10s' } },
  discardResponseBodies: true,
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)'],
};

export function setup() {
  if (!__ENV.R3_BASE_URL?.startsWith('https://') || !probes[mode]) throw Error('Sonda TLS inválida');
}

export function probe() {
  const [path, expected] = probes[mode];
  const run = __ENV.R3_RUN_ID;
  const seq = exec.scenario.iterationInTest;
  if (seq === 0) console.log(JSON.stringify({ run, service: 'gateway', started: exec.scenario.startTime }));
  const sent = Date.now();
  const result = http.get(`${__ENV.R3_BASE_URL}${path}`, {
    headers: { 'X-Request-ID': `${run}-gateway-${seq}` }, timeout: '8s', redirects: 0,
    responseCallback: http.expectedStatuses(expected),
  });
  console.log(JSON.stringify({ run, service: 'gateway', seq, sent, received: Date.now(),
    status: result.status, expected, latency_ms: result.timings.duration }));
  if (mode === 'route') sleep(1);
}
