# CollaBoard · Vista de Despliegue — Final P4

Despliegue con Docker Compose sobre un host (Node 1). Inspirada en `Deploy(1)(1).drawio`,
actualizada al Prototipo 4: `collaboration-api` escalada a 3 réplicas (P1), réplica
Hot/Warm de `board-db` (R1), clúster MongoDB `rs0` de 3 nodos (R3), y la segmentación
de red en 8 zonas (S3). El navegador también habla con Google Identity (login OIDC).

Cada contenedor muestra su runtime y, cuando aplica, el puerto `publicado:interno`.
Los servicios se agrupan por la red Docker a la que pertenecen (aislamiento S3).

```mermaid
flowchart TB
  browser([Navegador / LAN]):::actor
  google([Google Identity<br/>accounts.google.com]):::ext

  subgraph host["Host · Node 1 (Docker Engine)"]
    direction TB

    subgraph edgenet["red: edge"]
      rp["reverse-proxy<br/>Nginx Alpine<br/>8443:443 · 8088:80"]:::c
    end

    subgraph appnet["red: app"]
      gw["gateway<br/>Nginx<br/>8081 interno"]:::c
      web["web-ssr<br/>Node.js 24<br/>3000"]:::c
      pui["pixels-ui<br/>Nginx estático<br/>3080:80"]:::c
      auth["auth-api<br/>Go 1.23<br/>8001"]:::c
      c1["collaboration-api #1<br/>Python/FastAPI<br/>8000"]:::c
      c2["collaboration-api #2<br/>Python/FastAPI<br/>8000"]:::c
      c3["collaboration-api #3<br/>Python/FastAPI<br/>8000"]:::c
      pizarra["pizarra-api<br/>Python/FastAPI<br/>8000"]:::c
      chat["chat-api<br/>Java 21/Spring<br/>8090"]:::c
      pixels["pixels-api<br/>Rust/Axum<br/>8000"]:::c
      notif["notification-api<br/>.NET 8<br/>8080"]:::c
    end

    subgraph usernet["red: net-user"]
      userdb[("user-db<br/>PostgreSQL 16<br/>15432:5432")]:::d
    end
    subgraph boardnet["red: net-board"]
      boarddb[("board-db primario<br/>PostgreSQL 16<br/>5432")]:::d
      boardrep[("board-db-replica<br/>PostgreSQL 16 · R1")]:::d
    end
    subgraph canvasnet["red: net-canvas"]
      canvasdb[("canvas-db<br/>PostgreSQL 16<br/>15434:5432")]:::d
    end
    subgraph notifnet["red: net-notif"]
      notifdb[("notification-db<br/>PostgreSQL 16")]:::d
    end
    subgraph mongonet["red: net-mongo"]
      m1[("pixels-nosqldb<br/>MongoDB 7 · PRIMARY<br/>27017")]:::d
      m2[("mongo-node-2<br/>MongoDB 7 · SECONDARY")]:::d
      m3[("mongo-node-3<br/>MongoDB 7 · SECONDARY")]:::d
    end
    subgraph mqnet["red: net-mq"]
      mq["rabbitmq<br/>RabbitMQ 3.13<br/>5672 · 15672 consola"]:::b
      worker["message-worker<br/>.NET 8 Worker"]:::c
    end
  end

  %% Tráfico de borde
  browser -->|HTTPS 8443 / WSS| rp
  browser -->|OAuth redirect| google
  web -.->|OIDC code exchange| google
  auth -.->|verifica id_token| google

  rp --> gw
  rp --> web
  rp --> pui

  %% Gateway hacia servicios (app)
  gw --> auth
  gw --> c1
  gw --> c2
  gw --> c3
  gw --> pizarra
  gw --> chat
  gw --> pixels
  gw --> notif

  %% Persistencia (cruza a las redes de datos)
  auth --> userdb
  c1 --> boarddb
  c2 --> boarddb
  c3 --> boarddb
  boarddb -.->|WAL streaming| boardrep
  pizarra --> canvasdb
  notif --> notifdb
  chat --> m1
  pixels --> m1
  m1 -.-> m2
  m1 -.-> m3

  %% Mensajería
  c1 --> mq
  notif --> mq
  worker --> mq

  classDef actor fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95;
  classDef ext fill:#FEF3C7,stroke:#D97706,color:#92400E;
  classDef c fill:#FFFFFF,stroke:#111827,color:#111827;
  classDef d fill:#ECFDF5,stroke:#059669,color:#065F46;
  classDef b fill:#FFF7ED,stroke:#EA580C,color:#9A3412;
```

## Notas de despliegue

- **Segmentación (S3):** cada base vive en su red Docker; solo su servicio dueño la alcanza.
  `app` conecta los servicios entre sí; `edge` es la única expuesta al exterior.
- **P1 — Load Balancer:** `collaboration-api` se levanta con `--scale collaboration-api=3`;
  el `gateway` balancea con `proxy_next_upstream` y reparte por réplica sana.
- **R1 — Replicación:** `board-db-replica` sigue al primario por *WAL streaming*; ante caída
  se promueve (`pg_promote`) y el pool reconecta (`pool_pre_ping=True`).
- **R3 — Clúster Mongo:** `rs0` de 3 nodos con elección automática de PRIMARY; `chat-api` y
  `pixels-api` se conectan con URI multi-nodo (archivo `docker-compose.r3.yml`).
- **Login Google:** el navegador va a Google; `web-ssr` canjea el `code` del lado servidor
  y guarda la sesión en cookie HttpOnly (el token nunca llega al JavaScript).
- Puertos `publicado:interno` según `docker-compose.yml` y overrides; los internos no
  publicados solo son visibles dentro de su red Docker.
