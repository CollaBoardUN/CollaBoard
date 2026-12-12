package edu.collaboard.chat;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.mongodb.ReadConcern;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.MACSigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.sun.net.httpserver.HttpServer;
import edu.collaboard.chat.data.ChatMessage;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import org.bson.Document;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

@EnabledIfEnvironmentVariable(named = "TEST_R3_CHAT_MONGO_URI", matches = ".+")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class ChatR3IntegrationTest {
    private static final String SECRET = UUID.randomUUID().toString() + UUID.randomUUID();
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final AtomicBoolean COLLAB_UNAVAILABLE = new AtomicBoolean();
    private static HttpServer fixture;

    @LocalServerPort int port;
    @Autowired MongoTemplate mongo;

    @DynamicPropertySource
    static void configure(DynamicPropertyRegistry properties) throws IOException {
        String uri = System.getenv("TEST_R3_CHAT_MONGO_URI");
        if (uri == null || !uri.contains("/chat?") || !uri.contains("authSource=chat")
                || !uri.contains("replicaSet=rs0") || !uri.contains("retryWrites=true")) {
            throw new IllegalArgumentException("Se requiere la URI privada de Chat en el sandbox rs0");
        }
        fixture = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        fixture.createContext("/", exchange -> {
            String path = exchange.getRequestURI().getPath();
            if (!path.contains("/boards/")) {
                exchange.sendResponseHeaders(503, -1);
                exchange.close();
                return;
            }
            String board = path.substring(path.indexOf("/boards/") + "/boards/".length()).split("/")[0];
            Object body = path.endsWith("/recipients")
                    ? Map.of("recipient_ids", List.of("beto"))
                    : Map.of("id", board, "board_id", board, "board_name", "R3", "role", "editor");
            int status = COLLAB_UNAVAILABLE.get() ? 503 : 200;
            byte[] data = JSON.writeValueAsBytes(body);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, data.length);
            try (var output = exchange.getResponseBody()) {
                output.write(data);
            }
        });
        fixture.start();
        String base = "http://127.0.0.1:" + fixture.getAddress().getPort();
        properties.add("spring.data.mongodb.uri", () -> uri);
        properties.add("collaboard.jwt.secret", () -> SECRET);
        properties.add("collaboard.jwt.issuer", () -> "collaboard-auth");
        properties.add("collaboard.collaboration.url", () -> base);
        properties.add("collaboard.collaboration.cache-ttl-ms", () -> "0");
        properties.add("collaboard.notifications.url", () -> base);
        properties.add("collaboard.notifications.service-token", () -> "r3-prompt05-fixture");
        properties.add("collaboard.notifications.poll-ms", () -> "3600000");
        properties.add("logging.level.org.mongodb.driver", () -> "OFF");
    }

    @AfterAll
    static void stopFixture() {
        if (fixture != null) fixture.stop(0);
    }

    @Test
    void retryReturnsTheOriginalMessageAndMajoritySeesOneDurableRecord() throws Exception {
        String board = UUID.randomUUID().toString();

        COLLAB_UNAVAILABLE.set(true);
        try {
            assertThat(send(board, "texto inicial").statusCode()).isEqualTo(503);
        } finally {
            COLLAB_UNAVAILABLE.set(false);
        }
        HttpResponse<String> initial = send(board, "texto confirmado");
        assertThat(initial.statusCode()).isEqualTo(201);
        HttpResponse<String> repeated = send(board, "texto distinto");
        assertThat(repeated.statusCode()).isEqualTo(200);
        assertThat(JSON.readTree(repeated.body())).isEqualTo(JSON.readTree(initial.body()));

        var messages = mongo.getCollection(mongo.getCollectionName(ChatMessage.class))
                .withReadConcern(ReadConcern.MAJORITY);
        var key = new Document("boardId", board).append("senderId", "r3-prompt05")
                .append("clientMessageId", "r3-p05-idempotency");
        assertThat(messages.countDocuments(key)).isEqualTo(1);
        var stored = messages.find(key).first();
        assertThat(stored).containsEntry("text", "texto confirmado");
        assertThat(stored.get("notification_event", Document.class)).containsEntry("recipient_ids", List.of("beto"));
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "TEST_R3_CHAT_FAILOVER", matches = "true")
    void recoversConfirmedWritesAfterSandboxPrimaryIsKilled() throws Exception {
        String board = UUID.randomUUID().toString();
        String baseline = "r3-before-" + UUID.randomUUID();
        assertThat(send(board, "antes del fallo", baseline).statusCode()).isEqualTo(201);
        assertThat(majorityCount(board, baseline)).isEqualTo(1);
        System.out.println("R3_CHAT_READY");
        long t0 = Long.parseLong(awaitMarker("r3-chat-killed").trim());

        String committed = null;
        String messageId = null;
        long deadline = System.nanoTime() + Duration.ofSeconds(32).toNanos();
        while (System.nanoTime() < deadline) {
            String id = "r3-after-" + UUID.randomUUID();
            long sent = System.currentTimeMillis();
            assertThat(sent).isGreaterThanOrEqualTo(t0);
            HttpResponse<String> reply;
            try {
                reply = send(board, "después del fallo", id);
            } catch (IOException transientNetwork) {
                System.out.println("R3_CHAT_ATTEMPT transport-error");
                continue;
            }
            System.out.println("R3_CHAT_ATTEMPT status=" + reply.statusCode());
            if (reply.statusCode() == 201) {
                assertThat(majorityCount(board, id)).isEqualTo(1);
                committed = id;
                messageId = JSON.readTree(reply.body()).path("id").asText();
                System.out.printf("R3_CHAT_T2 %d sent=%d client_id=%s message_id=%s%n",
                        System.currentTimeMillis(), sent, id, messageId);
                break;
            }
            assertThat(reply.statusCode()).isEqualTo(503);
            Thread.sleep(150);
        }
        assertThat(committed).isNotNull();
        HttpResponse<String> replay = send(board, "reintento", committed);
        assertThat(replay.statusCode()).isEqualTo(200);
        assertThat(JSON.readTree(replay.body()).path("id").asText()).isEqualTo(messageId);
        awaitMarker("r3-chat-rejoined");
        assertThat(majorityCount(board, baseline)).isEqualTo(1);
        assertThat(majorityCount(board, committed)).isEqualTo(1);
        System.out.println("R3_CHAT_MAJORITY_BEFORE_AND_AFTER 2/2 duplicates=0");
    }

    private long majorityCount(String board, String id) {
        return mongo.getCollection(mongo.getCollectionName(ChatMessage.class))
                .withReadConcern(ReadConcern.MAJORITY)
                .countDocuments(new Document("boardId", board)
                        .append("senderId", "r3-prompt05").append("clientMessageId", id));
    }

    private static String awaitMarker(String name) throws Exception {
        Path marker = Path.of("/tmp", name);
        long deadline = System.nanoTime() + Duration.ofSeconds(45).toNanos();
        while (System.nanoTime() < deadline) {
            if (Files.isRegularFile(marker)) {
                return Files.readString(marker);
            }
            Thread.sleep(100);
        }
        throw new IllegalStateException("El coordinador no creó " + name);
    }

    private HttpResponse<String> send(String board, String text) throws Exception {
        return send(board, text, "r3-p05-idempotency");
    }

    private HttpResponse<String> send(String board, String text, String clientMessageId) throws Exception {
        var token = new SignedJWT(new JWSHeader(JWSAlgorithm.HS256), new JWTClaimsSet.Builder()
                .issuer("collaboard-auth").subject("r3-prompt05").claim("name", "Fixture R3")
                .expirationTime(Date.from(Instant.now().plusSeconds(300))).build());
        token.sign(new MACSigner(SECRET));
        var request = HttpRequest.newBuilder(URI.create("http://localhost:" + port + "/api/chat/boards/" + board + "/messages"))
                .timeout(Duration.ofSeconds(8))
                .header("Authorization", "Bearer " + token.serialize())
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(
                        Map.of("text", text, "client_message_id", clientMessageId))))
                .build();
        return HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString());
    }
}
