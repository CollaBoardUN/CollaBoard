"""Configuración leída de variables de entorno (o de un archivo .env).

Así no hay contraseñas ni claves escritas en el código.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# Conexión a PostgreSQL (CanvasDB exclusiva de persistencia). Formato:
# postgresql+psycopg://USUARIO:CLAVE@HOST:PUERTO/BASE
CANVAS_DATABASE_URL = os.getenv(
    "CANVAS_DATABASE_URL",
    os.getenv("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/canvas"),
)
DATABASE_URL = CANVAS_DATABASE_URL

# URL interna del servicio de Colaboración (para validar accesos y notificar metadata)
COLABORACION_SERVICE_URL = os.getenv(
    "COLABORACION_SERVICE_URL",
    os.getenv("COLABORACION_URL", "http://colaboracion-backend:8000"),
)

# Debe ser EXACTAMENTE la misma clave y algoritmo que usa el módulo de auth
# de tu compañero para firmar los tokens JWT.
JWT_SECRET = os.getenv("JWT_SECRET", "cambia-esto-por-la-clave-del-equipo")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")

# Modo desarrollo: permite probar sin login mandando el header X-User-Id.
# NUNCA dejarlo en "true" en producción.
AUTH_DEV_MODE = os.getenv("AUTH_DEV_MODE", "false").lower() == "true"

# URL del frontend: se usa para armar los links de invitación y para CORS.
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")

# Autosave (Persona 4): segundos tras el último cambio antes de guardar, y tope
# de espera si se sigue dibujando sin parar.
AUTOSAVE_DEBOUNCE_SECONDS = float(os.getenv("AUTOSAVE_DEBOUNCE_SECONDS", "2"))
AUTOSAVE_MAX_WAIT_SECONDS = float(os.getenv("AUTOSAVE_MAX_WAIT_SECONDS", "10"))

# Cada cuántos segundos (como mucho) se crea una versión automática mientras se edita.
AUTOSAVE_SNAPSHOT_EVERY_SECONDS = float(os.getenv("AUTOSAVE_SNAPSHOT_EVERY_SECONDS", "300"))

INTERNAL_SERVICE_TOKEN = os.getenv(
    "INTERNAL_SERVICE_TOKEN",
    os.getenv("NOTIFICATIONS_SERVICE_TOKEN", "token-de-servicio-solo-desarrollo"),
)

# PEP · Caché de decisiones de autorización del PDP (Escenario S5, Cache-Aside).
# 0 = caché desactivada (baseline de rendimiento); > 0 = TTL máximo en segundos.
AUTHZ_CACHE_TTL_SECONDS = float(os.getenv("AUTHZ_CACHE_TTL_SECONDS", "2.0"))

# Revalidación periódica de rol en WebSockets abiertos (debe ser <= 5 s junto con el TTL).
ROLE_RECHECK_SECONDS = float(os.getenv("ROLE_RECHECK_SECONDS", "2.0"))

# Resiliencia PEP -> PDP (Escenario R4: Circuit Breaker + Bulkhead + Timeout + Stale-While-Error).
CB_FAILURE_THRESHOLD = int(os.getenv("CB_FAILURE_THRESHOLD", "3"))
CB_RECOVERY_TIMEOUT_SECONDS = float(os.getenv("CB_RECOVERY_TIMEOUT_SECONDS", "5.0"))
CB_HTTP_TIMEOUT_SECONDS = float(os.getenv("CB_HTTP_TIMEOUT_SECONDS", "0.8"))
CB_BULKHEAD_MAX_CONCURRENCY = int(os.getenv("CB_BULKHEAD_MAX_CONCURRENCY", "16"))
CB_STALE_READONLY_TTL_SECONDS = float(os.getenv("CB_STALE_READONLY_TTL_SECONDS", "30.0"))

# Si es false (producción / P3), Pizarra NO monta los routers CRUD legacy de tableros/invitaciones
# (colaboracion-api es la única autoridad). Se activa en conftest.py para tests unitarios P1.
LEGACY_BOARDS_ROUTES_ENABLED = os.getenv("LEGACY_BOARDS_ROUTES_ENABLED", "false").lower() == "true"
