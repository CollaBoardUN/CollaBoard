package edu.collaboard.chat.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

/**
 * Policy Enforcement Point (PEP) de Chat con Cache-Aside (S5) y Resiliencia R4:
 * Circuit Breaker (CLOSED / OPEN / HALF_OPEN) + Bulkhead + Timeout corto + Stale-While-Error.
 *
 * - En condiciones normales consulta /internal/boards/{id}/access y cachea por cacheTtlMs (2 s).
 * - Si el PDP (collaboration-api) falla por red/timeout/5xx, abre el circuito tras
 *   cbFailureThreshold fallos consecutivos y falla rápido (< 2 ms, 0 llamadas HTTP).
 * - Respuestas 403/404 son decisiones válidas de negocio: NO abren el circuito y purgan caché.
 * - En modo degradado (Stale-While-Error), preserva solo lecturas ("chat:read", "chat:connect")
 *   para miembros previamente verificados y bloquea fail-closed (503) cualquier envío ("chat:send")
 *   o usuario desconocido.
 */
@Component
public class CollaborationClient implements BoardPermissions {
    private static final Logger log = LoggerFactory.getLogger(CollaborationClient.class);
    private static final Set<String> READONLY_CHAT_ACTIONS = Set.of("chat:read", "chat:connect");

    public enum CircuitState {
        CLOSED,
        OPEN,
        HALF_OPEN
    }

    private final RestTemplate http;
    private final String baseUrl;
    private final String boardsPath;
    private final String serviceToken;
    private final long timeoutMs;
    private final long cacheTtlMs;
    private final int cbFailureThreshold;
    private final long cbRecoveryTimeoutMs;
    private final int cbBulkheadMax;
    private final long cbStaleReadonlyTtlMs;
    private final Semaphore bulkhead;
    private final ConcurrentMap<String, CachedDecision> decisionCache = new ConcurrentHashMap<>();

    // Estado sincronizado del Circuit Breaker
    private final Object cbLock = new Object();
    private CircuitState cbState = CircuitState.CLOSED;
    private int consecutiveFailures = 0;
    private long openedAtMs = 0L;
    private final AtomicBoolean halfOpenInFlight = new AtomicBoolean(false);

    // Contadores de telemetría (R4 + S5)
    private final AtomicLong cacheHits = new AtomicLong();
    private final AtomicLong cacheMisses = new AtomicLong();
    private final AtomicLong cacheInvalidations = new AtomicLong();
    private final AtomicLong transitions = new AtomicLong();
    private final AtomicLong totalSuccesses = new AtomicLong();
    private final AtomicLong totalFailures = new AtomicLong();
    private final AtomicLong fastFails = new AtomicLong();
    private final AtomicLong bulkheadRejections = new AtomicLong();
    private final AtomicLong staleReadonlyFallbacks = new AtomicLong();
    private final AtomicLong failClosedRejections = new AtomicLong();

    private record CachedDecision(
            JsonNode board,
            Set<String> permissions,
            long expiresAtMs,
            long staleUntilMs) {}

    public CollaborationClient(
            RestTemplateBuilder builder,
            String baseUrl,
            String boardsPath,
            long timeoutMs,
            String serviceToken,
            long cacheTtlMs) {
        this(builder, baseUrl, boardsPath, timeoutMs, serviceToken, cacheTtlMs, 3, 5000L, 16, 30000L);
    }

    @Autowired
    public CollaborationClient(
            RestTemplateBuilder builder,
            @Value("${collaboard.collaboration.url}") String baseUrl,
            @Value("${collaboard.collaboration.boards-path:/internal/boards}") String boardsPath,
            @Value("${collaboard.collaboration.timeout-ms:800}") long timeoutMs,
            @Value("${collaboard.collaboration.service-token:${collaboard.notifications.service-token:}}") String serviceToken,
            @Value("${collaboard.collaboration.cache-ttl-ms:2000}") long cacheTtlMs,
            @Value("${collaboard.collaboration.cb-failure-threshold:3}") int cbFailureThreshold,
            @Value("${collaboard.collaboration.cb-recovery-timeout-ms:5000}") long cbRecoveryTimeoutMs,
            @Value("${collaboard.collaboration.cb-bulkhead-max:16}") int cbBulkheadMax,
            @Value("${collaboard.collaboration.cb-stale-readonly-ttl-ms:30000}") long cbStaleReadonlyTtlMs) {
        this.timeoutMs = Math.max(50L, timeoutMs);
        this.http = builder
                .setConnectTimeout(Duration.ofMillis(this.timeoutMs))
                .setReadTimeout(Duration.ofMillis(this.timeoutMs))
                .build();
        this.baseUrl = baseUrl.replaceAll("/$", "");
        this.boardsPath = boardsPath.replaceAll("/$", "");
        this.serviceToken = serviceToken == null ? "" : serviceToken;
        this.cacheTtlMs = Math.max(0L, cacheTtlMs);
        this.cbFailureThreshold = Math.max(1, cbFailureThreshold);
        this.cbRecoveryTimeoutMs = Math.max(50L, cbRecoveryTimeoutMs);
        this.cbBulkheadMax = Math.max(1, cbBulkheadMax);
        this.cbStaleReadonlyTtlMs = Math.max(0L, cbStaleReadonlyTtlMs);
        this.bulkhead = new Semaphore(this.cbBulkheadMax);
    }

    @Override
    public JsonNode requireBoard(String token, String boardId) {
        return requireAction(token, boardId, "chat:read");
    }

    @Override
    public JsonNode requireAction(String token, String boardId, String action) {
        String cacheKey = boardId + "|" + token;
        long now = System.currentTimeMillis();

        // 1. Hit en caché fresca (S5 Cache-Aside)
        if (cacheTtlMs > 0) {
            CachedDecision hit = decisionCache.get(cacheKey);
            if (hit != null && hit.expiresAtMs() > now) {
                cacheHits.incrementAndGet();
                if (!hit.permissions().isEmpty() && action != null && !hit.permissions().contains(action)) {
                    throw new ActionForbiddenException();
                }
                return hit.board();
            }
        }
        cacheMisses.incrementAndGet();

        // 2. Circuit Breaker (R4): si está OPEN (o HALF_OPEN con sonda en vuelo), fallar rápido
        ProbeDecision gate = allowRequest();
        if (!gate.allowed()) {
            return degradedOrFailClosed(cacheKey, action, now);
        }

        // 3. Bulkhead no bloqueante (R4): limita llamadas HTTP concurrentes hacia el PDP
        if (!bulkhead.tryAcquire()) {
            if (gate.probe()) {
                halfOpenInFlight.set(false);
            }
            bulkheadRejections.incrementAndGet();
            return degradedOrFailClosed(cacheKey, action, now);
        }

        boolean isInternal = boardsPath.contains("/internal/");
        String url = isInternal
                ? baseUrl + boardsPath + "/" + encode(boardId) + "/access"
                    + (action != null ? "?action=" + encode(action) : "")
                : baseUrl + boardsPath + "/" + encode(boardId);
        try {
            // URI ya codificada: evita doble codificación de `%` en RestTemplate.
            JsonNode body = http.exchange(URI.create(url), HttpMethod.GET, request(token), JsonNode.class).getBody();
            if (body == null || !body.isObject()) {
                recordFailure();
                return degradedOrFailClosed(cacheKey, action, System.currentTimeMillis());
            }
            String resolvedBoardId = body.hasNonNull("board_id")
                    ? body.path("board_id").asText()
                    : body.path("id").asText();
            if (!boardId.equals(resolvedBoardId)) {
                recordFailure();
                return degradedOrFailClosed(cacheKey, action, System.currentTimeMillis());
            }

            // Respuesta legítima del PDP -> cierra circuito si estaba en HALF_OPEN
            recordSuccess();

            ObjectNode normalized = body.deepCopy();
            if (!normalized.hasNonNull("id")) {
                normalized.put("id", resolvedBoardId);
            }
            if (!normalized.hasNonNull("name") && normalized.hasNonNull("board_name")) {
                normalized.put("name", normalized.path("board_name").asText());
            }
            normalized.put("degraded", false);

            Set<String> perms = new HashSet<>();
            JsonNode permsNode = body.get("permissions");
            if (permsNode != null && permsNode.isArray()) {
                permsNode.forEach(p -> {
                    if (p != null && p.isTextual()) perms.add(p.asText());
                });
            }
            if (cacheTtlMs > 0) {
                long doneAt = System.currentTimeMillis();
                long staleWindow = Math.max(cacheTtlMs, cbStaleReadonlyTtlMs);
                decisionCache.put(
                        cacheKey,
                        new CachedDecision(normalized, perms, doneAt + cacheTtlMs, doneAt + staleWindow));
            }
            if (body.has("allowed") && !body.path("allowed").asBoolean(true)) {
                throw new ActionForbiddenException();
            }
            return normalized;
        } catch (HttpStatusCodeException error) {
            if (error.getStatusCode() == HttpStatus.NOT_FOUND || error.getStatusCode() == HttpStatus.FORBIDDEN) {
                // 403/404 es decisión válida de negocio del PDP: NO abre el circuito y purga caché.
                recordSuccess();
                decisionCache.remove(cacheKey);
                throw new BoardUnavailableException();
            }
            recordFailure();
            return degradedOrFailClosed(cacheKey, action, System.currentTimeMillis());
        } catch (RestClientException error) {
            recordFailure();
            return degradedOrFailClosed(cacheKey, action, System.currentTimeMillis());
        } finally {
            bulkhead.release();
        }
    }

    @Override
    public List<String> memberIds(String token, String boardId) {
        ProbeDecision gate = allowRequest();
        if (!gate.allowed()) {
            failClosedRejections.incrementAndGet();
            throw new CollaborationUnavailableException();
        }
        if (!bulkhead.tryAcquire()) {
            if (gate.probe()) {
                halfOpenInFlight.set(false);
            }
            bulkheadRejections.incrementAndGet();
            failClosedRejections.incrementAndGet();
            throw new CollaborationUnavailableException();
        }

        boolean isInternal = boardsPath.contains("/internal/");
        String suffix = isInternal ? "/recipients" : "/members";
        try {
            JsonNode body = http.exchange(URI.create(baseUrl + boardsPath + "/" + encode(boardId) + suffix),
                    HttpMethod.GET, request(token), JsonNode.class).getBody();
            List<String> ids = new ArrayList<>();
            if (body != null && body.isObject() && body.has("recipient_ids") && body.get("recipient_ids").isArray()) {
                body.get("recipient_ids").forEach(node -> {
                    if (node == null || !node.isTextual() || node.asText().isBlank()) {
                        throw new CollaborationUnavailableException();
                    }
                    ids.add(node.asText());
                });
                recordSuccess();
                return ids;
            }
            if (body != null && body.isArray()) {
                body.forEach(member -> {
                    JsonNode id = member.get("user_id");
                    if (id == null || !id.isTextual() || id.asText().isBlank()) {
                        throw new CollaborationUnavailableException();
                    }
                    ids.add(id.asText());
                });
                recordSuccess();
                return ids;
            }
            recordFailure();
            failClosedRejections.incrementAndGet();
            throw new CollaborationUnavailableException();
        } catch (HttpStatusCodeException error) {
            if (error.getStatusCode() == HttpStatus.NOT_FOUND || error.getStatusCode() == HttpStatus.FORBIDDEN) {
                recordSuccess();
                throw new BoardUnavailableException();
            }
            recordFailure();
            failClosedRejections.incrementAndGet();
            throw new CollaborationUnavailableException();
        } catch (RestClientException error) {
            recordFailure();
            failClosedRejections.incrementAndGet();
            throw new CollaborationUnavailableException();
        } finally {
            bulkhead.release();
        }
    }

    @Override
    public void invalidateBoard(String boardId) {
        cacheInvalidations.incrementAndGet();
        if (boardId == null || boardId.isBlank()) {
            decisionCache.clear();
            return;
        }
        String prefix = boardId + "|";
        decisionCache.keySet().removeIf(k -> k.startsWith(prefix));
    }

    public void resetCircuitBreaker() {
        synchronized (cbLock) {
            cbState = CircuitState.CLOSED;
            consecutiveFailures = 0;
            openedAtMs = 0L;
            halfOpenInFlight.set(false);
        }
        transitions.set(0);
        totalSuccesses.set(0);
        totalFailures.set(0);
        fastFails.set(0);
        bulkheadRejections.set(0);
        staleReadonlyFallbacks.set(0);
        failClosedRejections.set(0);
    }

    public CircuitState currentCircuitState() {
        synchronized (cbLock) {
            if (cbState == CircuitState.OPEN
                    && System.currentTimeMillis() - openedAtMs >= cbRecoveryTimeoutMs) {
                return CircuitState.HALF_OPEN;
            }
            return cbState;
        }
    }

    @Override
    public Map<String, Object> circuitBreakerStats() {
        CircuitState visibleState;
        int failuresSnapshot;
        double retryAfterSeconds = 0.0;
        long now = System.currentTimeMillis();
        synchronized (cbLock) {
            visibleState = currentCircuitState();
            failuresSnapshot = consecutiveFailures;
            if (cbState == CircuitState.OPEN) {
                long remMs = Math.max(0L, cbRecoveryTimeoutMs - (now - openedAtMs));
                retryAfterSeconds = Math.round((remMs / 1000.0) * 1000.0) / 1000.0;
            }
        }
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("service", "chat-api");
        stats.put("target", "collaboration-api");
        stats.put("state", visibleState.name());
        stats.put("consecutive_failures", failuresSnapshot);
        stats.put("failure_threshold", cbFailureThreshold);
        stats.put("recovery_timeout_ms", cbRecoveryTimeoutMs);
        stats.put("http_timeout_ms", timeoutMs);
        stats.put("stale_readonly_ttl_ms", cbStaleReadonlyTtlMs);
        stats.put("retry_after_seconds", retryAfterSeconds);
        stats.put("transitions", transitions.get());
        stats.put("total_successes", totalSuccesses.get());
        stats.put("total_failures", totalFailures.get());
        stats.put("fast_fails", fastFails.get());
        stats.put("bulkhead_in_flight", cbBulkheadMax - bulkhead.availablePermits());
        stats.put("bulkhead_max_concurrency", cbBulkheadMax);
        stats.put("bulkhead_rejections", bulkheadRejections.get());
        stats.put("stale_readonly_fallbacks", staleReadonlyFallbacks.get());
        stats.put("fail_closed_rejections", failClosedRejections.get());
        stats.put("cache", Map.of(
                "hits", cacheHits.get(),
                "misses", cacheMisses.get(),
                "invalidations", cacheInvalidations.get(),
                "entries", decisionCache.size()));
        return stats;
    }

    private record ProbeDecision(boolean allowed, boolean probe) {}

    private ProbeDecision allowRequest() {
        long now = System.currentTimeMillis();
        synchronized (cbLock) {
            if (cbState == CircuitState.CLOSED) {
                return new ProbeDecision(true, false);
            }
            if (cbState == CircuitState.OPEN) {
                if (now - openedAtMs >= cbRecoveryTimeoutMs) {
                    transitionToLocked(CircuitState.HALF_OPEN);
                    halfOpenInFlight.set(true);
                    return new ProbeDecision(true, true);
                }
                fastFails.incrementAndGet();
                return new ProbeDecision(false, false);
            }
            // HALF_OPEN
            if (halfOpenInFlight.compareAndSet(false, true)) {
                return new ProbeDecision(true, true);
            }
            fastFails.incrementAndGet();
            return new ProbeDecision(false, false);
        }
    }

    private void recordSuccess() {
        totalSuccesses.incrementAndGet();
        synchronized (cbLock) {
            consecutiveFailures = 0;
            halfOpenInFlight.set(false);
            if (cbState != CircuitState.CLOSED) {
                transitionToLocked(CircuitState.CLOSED);
            }
        }
    }

    private void recordFailure() {
        totalFailures.incrementAndGet();
        synchronized (cbLock) {
            consecutiveFailures++;
            boolean wasHalfOpen = (cbState == CircuitState.HALF_OPEN);
            halfOpenInFlight.set(false);
            if (wasHalfOpen || consecutiveFailures >= cbFailureThreshold) {
                openedAtMs = System.currentTimeMillis();
                if (cbState != CircuitState.OPEN) {
                    transitionToLocked(CircuitState.OPEN);
                }
            }
        }
    }

    private void transitionToLocked(CircuitState next) {
        CircuitState prev = cbState;
        cbState = next;
        transitions.incrementAndGet();
        log.warn("Circuit Breaker Chat PEP->PDP transicionó {} -> {} (fallos={})",
                prev, next, consecutiveFailures);
    }

    private JsonNode degradedOrFailClosed(String cacheKey, String action, long nowMs) {
        if (cacheTtlMs > 0 && action != null && READONLY_CHAT_ACTIONS.contains(action)) {
            CachedDecision stale = decisionCache.get(cacheKey);
            if (stale != null && stale.staleUntilMs() > nowMs) {
                if (!stale.permissions().isEmpty() && !stale.permissions().contains(action)) {
                    throw new ActionForbiddenException();
                }
                staleReadonlyFallbacks.incrementAndGet();
                ObjectNode degradedNode = stale.board().deepCopy();
                degradedNode.put("degraded", true);
                return degradedNode;
            }
        }
        failClosedRejections.incrementAndGet();
        throw new CollaborationUnavailableException();
    }

    private HttpEntity<Void> request(String token) {
        HttpHeaders headers = new HttpHeaders();
        headers.setBearerAuth(token);
        headers.setAccept(List.of(MediaType.APPLICATION_JSON));
        if (!serviceToken.isBlank()) {
            headers.set("X-Service-Token", serviceToken);
        }
        return new HttpEntity<>(headers);
    }

    private String encode(String value) {
        return java.net.URLEncoder.encode(value, java.nio.charset.StandardCharsets.UTF_8).replace("+", "%20");
    }

    public static class BoardUnavailableException extends RuntimeException {}
    public static class ActionForbiddenException extends RuntimeException {}
    public static class CollaborationUnavailableException extends RuntimeException {}
}
