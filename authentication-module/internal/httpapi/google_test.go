package httpapi

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/security"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/users"
)

// fakeGoogle simula al proveedor de Google sin salir a la red.
type fakeGoogle struct {
	identity GoogleIdentity
	err      error
}

func (g fakeGoogle) AuthCodeURL(state string) string {
	return "https://accounts.google.test/consent?state=" + state
}
func (g fakeGoogle) Exchange(_ context.Context, _ string) (GoogleIdentity, error) {
	return g.identity, g.err
}

func newGoogleApp(repo users.Repository, prov googleProvider) http.Handler {
	tokens := security.TokenService{Secret: []byte(strings.Repeat("g", 40)), TTL: time.Hour}
	return New(repo, tokens, "http://frontend.test", WithGoogle(prov))
}

// TestGoogleURLReturnsConsentURL verifica que /auth/google/url devuelva la URL de
// consentimiento con el state que envía web-ssr.
func TestGoogleURLReturnsConsentURL(t *testing.T) {
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, fakeGoogle{})
	rec := endpoint(app, "GET", "/auth/google/url?state=abc123", "", nil)
	if rec.Code != 200 {
		t.Fatalf("esperaba 200, got %d: %s", rec.Code, rec.Body.String())
	}
	var out struct {
		AuthURL string `json:"auth_url"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &out); err != nil {
		t.Fatalf("respuesta no es JSON: %v", err)
	}
	if !strings.Contains(out.AuthURL, "state=abc123") {
		t.Fatalf("la URL no incluye el state: %s", out.AuthURL)
	}
}

// TestGoogleURLRequiresState rechaza la petición sin state.
func TestGoogleURLRequiresState(t *testing.T) {
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, fakeGoogle{})
	rec := endpoint(app, "GET", "/auth/google/url", "", nil)
	if rec.Code != 400 {
		t.Fatalf("sin state esperaba 400, got %d", rec.Code)
	}
}

// TestGoogleExchangeCreatesAccount canjea el code y devuelve una sesión válida.
func TestGoogleExchangeCreatesAccount(t *testing.T) {
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-123", Email: "nuevo@example.com", EmailVerified: true, Name: "Nuevo Usuario",
	}}
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, prov)

	rec := endpoint(app, "POST", "/auth/google/exchange", `{"code":"abc"}`, nil)
	if rec.Code != 200 {
		t.Fatalf("esperaba 200, got %d: %s", rec.Code, rec.Body.String())
	}
	var s session
	if err := json.Unmarshal(rec.Body.Bytes(), &s); err != nil {
		t.Fatalf("respuesta no es JSON de sesión: %v", err)
	}
	if s.AccessToken == "" {
		t.Fatalf("no se entregó access_token: %s", rec.Body.String())
	}
	if s.User.Email != "nuevo@example.com" {
		t.Fatalf("usuario inesperado: %+v", s.User)
	}
}

// TestGoogleExchangeRejectsUnverifiedEmail no acepta correos no verificados.
func TestGoogleExchangeRejectsUnverifiedEmail(t *testing.T) {
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-9", Email: "sinverificar@example.com", EmailVerified: false, Name: "X",
	}}
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, prov)
	rec := endpoint(app, "POST", "/auth/google/exchange", `{"code":"abc"}`, nil)
	if rec.Code != 403 {
		t.Fatalf("esperaba 403 por correo no verificado, got %d", rec.Code)
	}
}

// TestGoogleExchangeLinksExistingAccount: una cuenta previa con el mismo correo se
// vincula a la identidad de Google en lugar de crear una cuenta nueva.
func TestGoogleExchangeLinksExistingAccount(t *testing.T) {
	repo := &fakeRepo{byEmail: map[string]users.User{
		"existe@example.com": {ID: "user-1", Name: "Previo", Email: "existe@example.com", PasswordHash: "hash"},
	}}
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-77", Email: "existe@example.com", EmailVerified: true, Name: "Previo Google",
	}}
	app := newGoogleApp(repo, prov)
	rec := endpoint(app, "POST", "/auth/google/exchange", `{"code":"c"}`, nil)
	if rec.Code != 200 {
		t.Fatalf("esperaba 200, got %d", rec.Code)
	}
	if len(repo.byEmail) != 1 {
		t.Fatalf("no debía crear una cuenta nueva: %d cuentas", len(repo.byEmail))
	}
}

// TestGoogleDisabledReturns404 confirma que sin credenciales los endpoints no existen.
func TestGoogleDisabledReturns404(t *testing.T) {
	tokens := security.TokenService{Secret: []byte(strings.Repeat("g", 40)), TTL: time.Hour}
	app := New(&fakeRepo{byEmail: map[string]users.User{}}, tokens, "http://frontend.test")
	rec := endpoint(app, "GET", "/auth/google/url?state=x", "", nil)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("sin Google esperaba 404, got %d", rec.Code)
	}
}
