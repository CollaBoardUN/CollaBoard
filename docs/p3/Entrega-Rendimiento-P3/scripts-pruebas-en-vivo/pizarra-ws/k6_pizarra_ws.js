import ws from 'k6/ws';
import { Counter, Rate, Trend } from 'k6/metrics';

const VUS = Number(__ENV.VUS || 10);
const DURATION_S = Number(__ENV.DURATION_S || 20);
const WS_URL = __ENV.WS_URL || '';

export const wsRtt = new Trend('ws_rtt_ms', true);
export const wsMessagesReceived = new Counter('ws_messages_received');
export const wsCursorSent = new Counter('ws_cursor_sent');
export const wsErrors = new Rate('ws_errors');

export const options = {
  insecureSkipTLSVerify: true,
  scenarios: {
    pizarra_ws: {
      executor: 'constant-vus',
      vus: VUS,
      duration: `${DURATION_S}s`,
      gracefulStop: '5s',
    },
  },
  summaryTrendStats: ['min', 'avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const sessionMs = Math.max(5000, (DURATION_S - 1) * 1000);
  let lastPingSent = 0;
  let synced = false;
  let closedCleanly = false;

  const res = ws.connect(WS_URL, {}, function (socket) {
    socket.on('open', function () {
      const jitter = 50 + (__VU % 20) * 50;
      socket.setTimeout(function () {
        // Enviar cursor cada 1s (genera fan-out N*(N-1) en la sala) y ping cada 1s (mide RTT real)
        const tick = () => {
          const x = Math.floor(Math.random() * 1000);
          const y = Math.floor(Math.random() * 800);
          socket.send(JSON.stringify({ type: 'cursor', x: x, y: y }));
          wsCursorSent.add(1);
          lastPingSent = Date.now();
          socket.send(JSON.stringify({ type: 'ping' }));
        };
        tick();
        socket.setInterval(tick, 1000);
      }, jitter);

      socket.setTimeout(function () {
        closedCleanly = true;
        socket.close();
      }, sessionMs);
    });

    socket.on('message', function (raw) {
      wsMessagesReceived.add(1);
      try {
        const msg = JSON.parse(raw);
        if (msg.type === 'sync') {
          synced = true;
        } else if (msg.type === 'pong' && lastPingSent > 0) {
          wsRtt.add(Math.max(0, Date.now() - lastPingSent));
          lastPingSent = 0;
        } else if (msg.type === 'error') {
          wsErrors.add(1);
        }
      } catch (_) {
        wsErrors.add(1);
      }
    });

    socket.on('error', function () {
      wsErrors.add(1);
    });

    socket.on('close', function () {
      if (!closedCleanly || !synced) {
        wsErrors.add(1);
      } else {
        wsErrors.add(0);
      }
    });
  });

  if (!res || res.status !== 101) {
    wsErrors.add(1);
  }
}
