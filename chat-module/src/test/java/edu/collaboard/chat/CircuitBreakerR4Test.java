package edu.collaboard.chat;

import static org.assertj.core.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import edu.collaboard.chat.service.CollaborationClient;
import edu.collaboard.chat.service.CollaborationClient.BoardUnavailableException;
import edu.collaboard.chat.service.CollaborationClient.CircuitState;
import edu.collaboard.chat.service.CollaborationClient.CollaborationUnavailableException;
import java.net.InetSocketAddress;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;

/**
 * Pruebas unitarias autónomas del Escenario R4 en Chat PEP (CollaborationClient):
 * Circuit Breaker (CLOSED -> OPEN -> HALF_OPEN -> CLOSED), fail-fast sin red,
 * diferenciación 404 vs 5xx y degradación Stale-While-Error solo-lectura.
 */
class CircuitBreakerR4Test {
    private static final ObjectMapper JSON = new ObjectMapper();
    private HttpServer pdp;
    private final AtomicBoolean pdpUp = new AtomicBoolean(true);
    private final AtomicInteger pdpCalls = new AtomicInteger(0);

    @BeforeEach
    void startFakePdp() throws Exception {
        pdp = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        pdp.createContext("/internal/boards/", exchange -> {
            pdpCalls.incrementAndGet();
            String auth = exchange.getRequestHeaders().getFirst("Authorization");
            int status;
            Object body;
            if (!pdpUp.get()) {
                status = 503;
                body = Map.of("detail", "PDP caído");
            } else if (auth != null && auth.contains("outsider")) {
                status = 404;
                body = Map.of("detail", "No encontrado");
            } else {
                status = 200;
                body = Map.of(
                        "board_id", "b-r4",
                        "board_name", "Tablero R4",
                        "owner_id", "ana",
                        "user_id", "beto",
                        "role", "editor",
                        "allowed", true,
                        "permissions", List.of("chat:read", "chat:send", "chat:connect"));
            }
            byte[] data = JSON.writeValueAsBytes(body);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, data.length);
            exchange.getResponseBody().write(data);
            exchange.close();
        });
        pdp.start();
    }

    @AfterEach
    void stopFakePdp() {
        if (pdp != null) {
            pdp.stop(0);
        }
    }

    @Test
    void circuitBreakerTransitionsAndPreservesReadOnlyStaleWhileBlockingSend() throws Exception {
        String url = "http://127.0.0.1:" + pdp.getAddress().getPort();
        CollaborationClient client = new CollaborationClient(
                new RestTemplateBuilder(),
                url,
                "/internal/boards",
                300L,   // timeoutMs
                "svc-token",
                120L,   // cacheTtlMs (fresco)
                3,      // cbFailureThreshold
                250L,   // cbRecoveryTimeoutMs
                4,      // cbBulkheadMax
                10000L  // cbStaleReadonlyTtlMs
        );

        // 1) Respuestas 404 legítimas NO deben abrir el Circuit Breaker
        for (int i = 0; i < 5; i++) {
            assertThatThrownBy(() -> client.requireAction("outsider-jwt", "b-r4", "chat:read"))
                    .isInstanceOf(BoardUnavailableException.class);
        }
        assertThat(client.currentCircuitState()).isEqualTo(CircuitState.CLOSED);

        // 2) Sembrar decisión positiva para Beto y esperar expiración fresca (120 ms)
        JsonNode ok = client.requireAction("beto-jwt", "b-r4", "chat:send");
        assertThat(ok.path("degraded").asBoolean()).isFalse();
        Thread.sleep(150);

        // 3) Cae el PDP -> tras 3 fallos de red/503 el circuito abre (OPEN), pero chat:read/connect degradan OK
        pdpUp.set(false);
        int callsBefore = pdpCalls.get();
        for (int i = 0; i < 3; i++) {
            JsonNode degraded = client.requireAction("beto-jwt", "b-r4", "chat:connect");
            assertThat(degraded.path("degraded").asBoolean()).isTrue();
        }
        assertThat(client.currentCircuitState()).isEqualTo(CircuitState.OPEN);
        assertThat(pdpCalls.get()).isEqualTo(callsBefore + 3);

        // 4) Mientras está OPEN: 0 llamadas HTTP al PDP, chat:read sobrevive y chat:send falla cerrado (503)
        long t0 = System.nanoTime();
        for (int i = 0; i < 10; i++) {
            assertThat(client.requireAction("beto-jwt", "b-r4", "chat:read").path("degraded").asBoolean()).isTrue();
            assertThatThrownBy(() -> client.requireAction("beto-jwt", "b-r4", "chat:send"))
                    .isInstanceOf(CollaborationUnavailableException.class);
            assertThatThrownBy(() -> client.requireAction("desconocido-jwt", "b-r4", "chat:read"))
                    .isInstanceOf(CollaborationUnavailableException.class);
        }
        double elapsedMs = (System.nanoTime() - t0) / 1_000_000.0;
        assertThat(elapsedMs).isLessThan(30.0);
        assertThat(pdpCalls.get()).isEqualTo(callsBefore + 3);

        // 5) Tras cbRecoveryTimeoutMs pasa a HALF_OPEN y al revivir el PDP cierra a CLOSED
        Thread.sleep(280);
        assertThat(client.currentCircuitState()).isEqualTo(CircuitState.HALF_OPEN);
        pdpUp.set(true);
        JsonNode recovered = client.requireAction("beto-jwt", "b-r4", "chat:send");
        assertThat(recovered.path("degraded").asBoolean()).isFalse();
        assertThat(client.currentCircuitState()).isEqualTo(CircuitState.CLOSED);
    }
}
