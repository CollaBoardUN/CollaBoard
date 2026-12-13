# CollaBoard · Vista de Componentes y Conectores (C&C) — Final P4

Arquitectura completa tras el Prototipo 4: balanceo de `collaboration-api` (P1),
réplica Hot/Warm de `board-db` (R1), *service discovery* en el borde (R2),
*event coalescing* en tiempo real (P2), clúster MongoDB `rs0` (R3), *circuit
breaker* PEP↔PDP (R4), interoperabilidad JSON Canvas (I1) e inicio de sesión con
Google (OAuth 2.0 / OIDC).

Los conectores llevan el protocolo real. `collaboration-api ×3` es un pool
*stateless* tras el balanceador del `gateway`. Google es un sistema externo al
que llega el navegador; el canje de tokens lo hace `web-ssr` del lado servidor.

```mermaid
flowchart LR
  %% ---------------- Actores y sistemas externos ----------------
  browser([Navegador]):::actor
  google([Google Identity<br/>OAuth 2.0 / OIDC]):::ext

  %% ---------------- Borde ----------------
  subgraph edge["Borde (edge)"]
    rp["reverse-proxy<br/>Nginx<br/>TLS · S1 · DNS-SD R2"]:::comp
  end

  %% ---------------- Presentación / Gateway ----------------
  gw["gateway<br/>Nginx · API Gateway<br/>+ Load Balancer (P1)<br/>+ DNS-SD (R2)"]:::comp
  web["web-ssr<br/>Node.js / Next.js<br/>sesión en cookie HttpOnly"]:::comp
  pui["pixels-ui<br/>SPA estática"]:::comp

  %% ---------------- Servicios de aplicación ----------------
  auth["auth-api<br/>Go<br/>JWT + refresh · login Google"]:::comp
  subgraph collabpool["collaboration-api ×3 (P1 · stateless)"]
    collab["collaboration-api<br/>Python / FastAPI<br/>PDP (RBAC S5) · Outbox"]:::comp
  end
  pizarra["pizarra-api<br/>Python / FastAPI<br/>PEP · JSON Canvas (I1)<br/>Circuit Breaker (R4)"]:::comp
  chat["chat-api<br/>Java / Spring Boot<br/>PEP · Circuit Breaker (R4)"]:::comp
  pixels["pixels-api<br/>Rust / Axum<br/>Coalescing + Write-Behind (P2)"]:::comp
  notif["notification-api<br/>C# / .NET 8"]:::comp
  worker["message-worker<br/>C# / .NET 8"]:::comp
  mq["rabbitmq<br/>Broker AMQP"]:::broker

  %% ---------------- Datos ----------------
  userdb[("user-db<br/>PostgreSQL")]:::db
  boarddb[("board-db (primario)<br/>PostgreSQL")]:::db
  boardrep[("board-db-replica<br/>PostgreSQL · Hot/Warm (R1)")]:::db
  canvasdb[("canvas-db<br/>PostgreSQL")]:::db
  notifdb[("notification-db<br/>PostgreSQL")]:::db
  subgraph mongors["MongoDB Replica Set rs0 (R3)"]
    m1[("pixels-nosqldb<br/>PRIMARY")]:::db
    m2[("mongo-node-2<br/>SECONDARY")]:::db
    m3[("mongo-node-3<br/>SECONDARY")]:::db
  end

  %% ---------------- Conectores ----------------
  browser -->|HTTPS / WSS| rp
  browser -->|redirección OAuth| google
  rp -->|HTTP + WS| gw
  rp -->|HTTP| web
  rp -->|HTTP| pui

  web -->|REST servidor→servidor| gw
  web -.->|canje de code (OIDC)| google

  gw -->|HTTP/REST| auth
  gw -->|HTTP/REST balanceado| collab
  gw -->|REST + WS| pizarra
  gw -->|REST + WS| chat
  gw -->|REST + WS| pixels
  gw -->|HTTP/REST| notif

  auth -->|verifica id_token| google
  pizarra -->|"/internal authz (PDP)"| collab
  chat -->|"/internal authz (PDP)"| collab

  %% Outbox / mensajería
  collab -->|publica eventos| mq
  notif -->|publica/consume| mq
  worker -->|consume tareas| mq

  %% Persistencia
  auth -->|SQL| userdb
  collab -->|"SQL (lectura/escritura)"| boarddb
  boarddb -.->|WAL streaming| boardrep
  pizarra -->|SQL| canvasdb
  notif -->|SQL| notifdb
  chat -->|"URI multi-nodo"| mongors
  pixels -->|"URI multi-nodo"| mongors
  m1 -.->|replicación / elección| m2
  m1 -.->|replicación / elección| m3

  classDef actor fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95;
  classDef ext fill:#FEF3C7,stroke:#D97706,color:#92400E;
  classDef comp fill:#FFFFFF,stroke:#111827,color:#111827;
  classDef db fill:#ECFDF5,stroke:#059669,color:#065F46;
  classDef broker fill:#FFF7ED,stroke:#EA580C,color:#9A3412;
```

## Leyenda de conectores

| Conector | Protocolo | Notas |
|---|---|---|
| Navegador → reverse-proxy | HTTPS / WSS | Canal seguro (S1) |
| reverse-proxy → gateway | HTTP + WS | Tramo interno |
| gateway → collaboration ×3 | HTTP/REST | Balanceo activo-activo, `proxy_next_upstream` (P1) |
| web-ssr ↔ Google | HTTPS (OIDC) | Canje del `code` del lado servidor; el token no toca el JS |
| auth-api → Google | HTTPS | Verifica `id_token` |
| pizarra/chat → collaboration | HTTP `/internal` | PEP→PDP con Circuit Breaker (R4) |
| collaboration/notif/worker ↔ rabbitmq | AMQP | Outbox sin duplicados (`SKIP LOCKED`) |
| board-db → board-db-replica | WAL streaming | Hot/Warm Spare (R1) |
| chat/pixels → MongoDB rs0 | URI multi-nodo | Clúster con elección de PRIMARY (R3) |
