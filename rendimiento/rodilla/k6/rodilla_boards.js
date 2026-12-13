// P4 · Curva de rodilla: carga CERRADA con pausa de 1 s sobre GET /api/boards.
//
// Camino: k6 -> reverse-proxy (TLS 1.3, red edge) -> gateway (least_conn)
//         -> collaboration-api (3 réplicas) -> board-db.
// Cada VU repite: GET /api/boards -> sleep(1 s). Con N VUs se ofrecen como máximo
// N / (R + 1 s) req/s (ley de Little), así que el throughput crece con N hasta que el
// cuello de botella se satura: ahí está la rodilla (mismo modelo que el lab 6).
//
// Fases de cada nivel: rampa (RAMP) -> estabilización (SETTLE) -> ventana medida.
// Solo cuentan las respuestas que TERMINAN dentro de la ventana
// [RAMP + SETTLE, RAMP + HOLD]: así X = respuestas / duración de la ventana no se
// infla con las peticiones en curso al principio o al final.
//
// Variables: BASE_URL, VUS, RAMP, HOLD, SETTLE (segundos), USERS, BOARDS_PER_USER,
//            THINK_MS (1000), TIMEOUT (120s, por encima de los 60 s del sistema para
//            que un cuelgue lo reporte el sistema con su código y no k6), SUMMARY.
import http from "k6/http";
import { sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "https://reverse-proxy";
const VUS = Number(__ENV.VUS || 10);
const RAMP = Number(__ENV.RAMP || 15);
const HOLD = Number(__ENV.HOLD || 75);
const SETTLE = Number(__ENV.SETTLE || 15);
const USERS = Number(__ENV.USERS || 10);
const BOARDS_PER_USER = Number(__ENV.BOARDS_PER_USER || 10);
const THINK_S = Number(__ENV.THINK_MS || 1000) / 1000;
const TIMEOUT = __ENV.TIMEOUT || "120s";
const PASSWORD = "Carga-P4-Rodilla-2026!";
const JSON_HEADERS = { "Content-Type": "application/json" };

// Códigos que se desglosan en el resumen (k6 solo muestra submétricas con umbral).
const STATUS = ["0", "200", "401", "429", "500", "502", "503", "504", "otro"];
// Códigos de error propios de k6 (https://grafana.com/docs/k6/latest/javascript-api/error-codes/).
const K6_ERRORS = ["1000", "1010", "1020", "1050", "1100", "1101", "1110", "1200", "1201",
  "1202", "1210", "1211", "1212", "1220", "1300", "1400", "1500", "1600", "otro"];

const latVentana = new Trend("lat_ventana", true);
const esperaVentana = new Trend("espera_ventana", true);
const conexionVentana = new Trend("conexion_ventana", true);
const respVentana = new Counter("resp_ventana");
const okVentana = new Counter("ok_ventana");
const codigoVentana = new Counter("codigo_ventana");
const k6errVentana = new Counter("k6err_ventana");
const codigoTotal = new Counter("codigo_total");

const thresholds = {
  lat_ventana: ["max>=0"],
  resp_ventana: ["count>=0"],
  ok_ventana: ["count>=0"],
};
for (const c of STATUS) {
  thresholds[`codigo_ventana{codigo:${c}}`] = ["count>=0"];
  thresholds[`codigo_total{codigo:${c}}`] = ["count>=0"];
}
for (const c of K6_ERRORS) thresholds[`k6err_ventana{ec:${c}}`] = ["count>=0"];

export const options = {
  scenarios: {
    carga: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: `${RAMP}s`, target: VUS },
        { duration: `${HOLD}s`, target: VUS },
      ],
      gracefulRampDown: "5s",
      gracefulStop: "5s",
    },
  },
  // El certificado de desarrollo solo cubre localhost; dentro de Docker se llega por el
  // nombre `reverse-proxy`. TLS 1.3 se negocia igual.
  insecureSkipTLSVerify: true,
  setupTimeout: "180s",
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  thresholds,
};

function login(i) {
  const email = `rodilla-${i}@collaboard.test`;
  const body = JSON.stringify({ name: `Rodilla ${i}`, email, password: PASSWORD, confirm_password: PASSWORD });
  const reg = http.post(`${BASE}/api/auth/register`, body, { headers: JSON_HEADERS, tags: { fase: "setup" } });
  if (reg.status === 200 || reg.status === 201) return reg.json("access_token");
  const res = http.post(`${BASE}/api/auth/login`, JSON.stringify({ email, password: PASSWORD }), {
    headers: JSON_HEADERS,
    tags: { fase: "setup" },
  });
  if (res.status !== 200) throw new Error(`login ${email}: HTTP ${res.status} ${res.body}`);
  return res.json("access_token");
}

export function setup() {
  const tokens = [];
  for (let i = 0; i < USERS; i++) {
    const token = login(i);
    const auth = { Authorization: `Bearer ${token}` };
    const list = http.get(`${BASE}/api/boards`, { headers: auth, tags: { fase: "setup" } });
    if (list.status !== 200) throw new Error(`listar: HTTP ${list.status} ${list.body}`);
    for (let b = list.json().length; b < BOARDS_PER_USER; b++) {
      const created = http.post(`${BASE}/api/boards`, JSON.stringify({ name: `Rodilla ${i}-${b}` }), {
        headers: Object.assign({}, auth, JSON_HEADERS),
        tags: { fase: "setup" },
      });
      if (created.status !== 201) throw new Error(`crear tablero: HTTP ${created.status} ${created.body}`);
    }
    tokens.push(token);
  }
  // Inicio del escenario: setup() termina justo antes de que arranquen los VUs.
  return { tokens, t0: Date.now() };
}

export default function (data) {
  const token = data.tokens[(__VU - 1) % data.tokens.length];
  const res = http.get(`${BASE}/api/boards`, {
    headers: { Authorization: `Bearer ${token}` },
    tags: { name: "GET /api/boards", fase: "carga" },
    timeout: TIMEOUT,
  });

  const codigo = STATUS.includes(String(res.status)) ? String(res.status) : "otro";
  codigoTotal.add(1, { codigo });

  const t = (Date.now() - data.t0) / 1000;
  if (t >= RAMP + SETTLE && t <= RAMP + HOLD) {
    respVentana.add(1);
    latVentana.add(res.timings.duration);
    esperaVentana.add(res.timings.waiting);
    conexionVentana.add(res.timings.connecting + res.timings.tls_handshaking);
    codigoVentana.add(1, { codigo });
    if (res.status === 200) okVentana.add(1);
    if (res.error_code) {
      const ec = K6_ERRORS.includes(String(res.error_code)) ? String(res.error_code) : "otro";
      k6errVentana.add(1, { ec });
    }
  }

  sleep(THINK_S);
}

export function handleSummary(data) {
  const out = {};
  // Los JWT no se guardan en la evidencia; t0 sí (lo usa campana_rodilla.py).
  if (data.setup_data) data.setup_data = { t0: data.setup_data.t0 };
  if (__ENV.SUMMARY) out[__ENV.SUMMARY] = JSON.stringify(data, null, 2);
  return out;
}
