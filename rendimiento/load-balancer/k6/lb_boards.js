// P4 · P1 Load Balancer: carga cerrada sobre las rutas de Colaboración.
//
// Camino completo: k6 -> reverse-proxy (TLS 1.3, red edge) -> gateway (balanceador)
// -> collaboration-api (N réplicas) -> board-db.
// Cada VU repite, sin pausa: GET /api/boards y GET /api/boards/{id}.
//
// Variables: BASE_URL, VUS, DURATION, USERS, BOARDS_PER_USER, THINK_MS, SUMMARY.
import http from "k6/http";
import { check, sleep } from "k6";

const BASE = __ENV.BASE_URL || "https://reverse-proxy";
const USERS = Number(__ENV.USERS || 10);
const BOARDS_PER_USER = Number(__ENV.BOARDS_PER_USER || 5);
const THINK_S = Number(__ENV.THINK_MS || 0) / 1000;
const PASSWORD = "Carga-P4-Balanceo-2026!";
const JSON_HEADERS = { "Content-Type": "application/json" };

export const options = {
  scenarios: {
    carga: {
      executor: "constant-vus",
      vus: Number(__ENV.VUS || 10),
      duration: __ENV.DURATION || "60s",
      gracefulStop: "10s",
    },
  },
  // El certificado de desarrollo solo cubre localhost; dentro de la red de Docker
  // se llega por el nombre `reverse-proxy`. El cifrado TLS 1.3 se negocia igual.
  insecureSkipTLSVerify: true,
  setupTimeout: "120s",
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  // Umbrales sin efecto (siempre se cumplen): hacen que el resumen traiga las
  // métricas solo de la fase medida (fase:carga), sin las peticiones de setup().
  thresholds: {
    "http_reqs{fase:carga}": ["count>=0"],
    "http_req_failed{fase:carga}": ["rate<=1"],
    "http_req_duration{fase:carga}": ["max>=0"],
  },
};

function login(i) {
  const email = `carga-lb-${i}@collaboard.test`;
  const body = JSON.stringify({
    name: `Carga LB ${i}`,
    email,
    password: PASSWORD,
    confirm_password: PASSWORD,
  });
  const reg = http.post(`${BASE}/api/auth/register`, body, {
    headers: JSON_HEADERS,
    tags: { fase: "setup" },
  });
  if (reg.status === 200 || reg.status === 201) {
    return reg.json("access_token");
  }
  const res = http.post(`${BASE}/api/auth/login`, JSON.stringify({ email, password: PASSWORD }), {
    headers: JSON_HEADERS,
    tags: { fase: "setup" },
  });
  if (res.status !== 200) {
    throw new Error(`login ${email}: HTTP ${res.status} ${res.body}`);
  }
  return res.json("access_token");
}

export function setup() {
  const users = [];
  for (let i = 0; i < USERS; i++) {
    const token = login(i);
    const auth = { Authorization: `Bearer ${token}` };
    const list = http.get(`${BASE}/api/boards`, { headers: auth, tags: { fase: "setup" } });
    let ids = list.status === 200 ? list.json().map((b) => b.id) : [];
    for (let b = ids.length; b < BOARDS_PER_USER; b++) {
      const created = http.post(
        `${BASE}/api/boards`,
        JSON.stringify({ name: `Tablero de carga ${i}-${b}` }),
        { headers: Object.assign({}, auth, JSON_HEADERS), tags: { fase: "setup" } },
      );
      if (created.status !== 201) {
        throw new Error(`crear tablero: HTTP ${created.status} ${created.body}`);
      }
      ids.push(created.json("id"));
    }
    users.push({ token, boards: ids.slice(0, BOARDS_PER_USER) });
  }
  return { users };
}

export default function (data) {
  const user = data.users[(__VU - 1) % data.users.length];
  const params = (name) => ({
    headers: { Authorization: `Bearer ${user.token}` },
    tags: { name, fase: "carga" },
    timeout: "60s",
  });

  const list = http.get(`${BASE}/api/boards`, params("GET /api/boards"));
  check(list, { "lista 200": (r) => r.status === 200 });

  const id = user.boards[Math.floor(Math.random() * user.boards.length)];
  const one = http.get(`${BASE}/api/boards/${id}`, params("GET /api/boards/{id}"));
  check(one, { "detalle 200": (r) => r.status === 200 });

  if (THINK_S > 0) sleep(THINK_S);
}

export function handleSummary(data) {
  const out = {};
  if (__ENV.SUMMARY) out[__ENV.SUMMARY] = JSON.stringify(data, null, 2);
  return out;
}
