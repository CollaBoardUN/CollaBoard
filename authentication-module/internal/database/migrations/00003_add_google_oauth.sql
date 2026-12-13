-- +goose Up
-- Soporte de inicio de sesión con Google (OpenID Connect).
-- Una cuenta puede autenticarse por contraseña, por Google, o ambas (vinculadas
-- por correo). Por eso password_hash deja de ser obligatorio: las cuentas creadas
-- solo con Google no tienen contraseña local.
ALTER TABLE auth.users ALTER COLUMN password_hash DROP NOT NULL;

-- google_sub es el identificador estable del usuario en Google (claim "sub" del
-- id_token). Es la clave de vinculación fiable: el correo puede cambiar, el sub no.
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS google_sub TEXT;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS avatar_url TEXT;

-- Un mismo sub de Google no puede quedar asociado a dos cuentas distintas.
CREATE UNIQUE INDEX IF NOT EXISTS auth_users_google_sub_unique
  ON auth.users (google_sub) WHERE google_sub IS NOT NULL;

-- Una cuenta debe tener al menos una forma de autenticarse: contraseña o Google.
ALTER TABLE auth.users ADD CONSTRAINT auth_users_has_credential
  CHECK (password_hash IS NOT NULL OR google_sub IS NOT NULL);

-- +goose Down
ALTER TABLE auth.users DROP CONSTRAINT IF EXISTS auth_users_has_credential;
DROP INDEX IF EXISTS auth.auth_users_google_sub_unique;
ALTER TABLE auth.users DROP COLUMN IF EXISTS avatar_url;
ALTER TABLE auth.users DROP COLUMN IF EXISTS google_sub;
-- No se revierte password_hash a NOT NULL: habría cuentas solo-Google sin valor.
