package httpapi

import (
	"context"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"
)

// googleProvider abstrae el cliente OAuth para poder simularlo en las pruebas.
type googleProvider interface {
	AuthCodeURL(state string) string
	Exchange(ctx context.Context, code string) (GoogleIdentity, error)
}

// GoogleIdentity es la identidad mínima devuelta por Google.
type GoogleIdentity struct {
	Sub           string
	Email         string
	EmailVerified bool
	Name          string
	Picture       string
}

// El flujo de Google lo coordina web-ssr para conservar la sesión en una cookie
// HttpOnly (el token nunca llega al JavaScript del navegador). Por eso Auth (Go)
// no redirige al navegador ni fija cookies aquí: expone dos endpoints que web-ssr
// llama desde el servidor.
//
//   GET  /auth/google/url?state=...   -> { "auth_url": "https://accounts.google..." }
//   POST /auth/google/exchange {code} -> misma sesión JSON que /auth/login
//
// web-ssr genera y valida el state (anti-CSRF) contra su propia cookie, recibe el
// callback de Google en /auth/google/callback (una página suya) y escribe la cookie.

type googleURLResponse struct {
	AuthURL string `json:"auth_url"`
}

func (a *api) googleURL(w http.ResponseWriter, r *http.Request) {
	if a.google == nil {
		fail(w, 404, "Inicio de sesión con Google no está habilitado")
		return
	}
	state := r.URL.Query().Get("state")
	if state == "" || len(state) > 256 {
		fail(w, 400, "Falta el parámetro state")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, 200, googleURLResponse{AuthURL: a.google.AuthCodeURL(state)})
}

type googleExchangeRequest struct {
	Code string `json:"code"`
}

func (a *api) googleExchange(w http.ResponseWriter, r *http.Request) {
	if a.google == nil {
		fail(w, 404, "Inicio de sesión con Google no está habilitado")
		return
	}
	var req googleExchangeRequest
	if !decode(w, r, &req) {
		return
	}
	if req.Code == "" || len(req.Code) > 2048 {
		fail(w, 400, "Falta el código de autorización")
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	id, err := a.google.Exchange(ctx, req.Code)
	if err != nil {
		fail(w, 502, "No fue posible validar la cuenta de Google")
		return
	}
	if !id.EmailVerified {
		fail(w, 403, "Tu cuenta de Google no tiene el correo verificado")
		return
	}
	email, ok := normalizeEmail(id.Email)
	if !ok {
		fail(w, 422, "La cuenta de Google no tiene un correo válido")
		return
	}
	name := strings.TrimSpace(id.Name)
	if name == "" || utf8.RuneCountInString(name) > 120 {
		name = email
	}

	user, err := a.repo.UpsertGoogle(ctx, id.Sub, name, email, id.Picture)
	if err != nil {
		fail(w, 500, "No fue posible crear la sesión con Google")
		return
	}
	// Reutiliza exactamente la misma respuesta de sesión que login/register.
	a.respondSession(w, r, 200, user)
}
