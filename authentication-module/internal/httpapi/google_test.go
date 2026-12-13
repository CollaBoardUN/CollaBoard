package httpapi

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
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
	return "https://accounts.google.test/consent?state=" + url.QueryEscape(state)
}
func (g fakeGoogle) Exchange(_ context.Context, _ string) (GoogleIdentity, error) {
	return g.identity, g.err
}

func newGoogleApp(repo users.Repository, prov googleProvider) http.Handler {
	tokens := security.TokenService{Secret: []byte(strings.Repeat("g", 40)), TTL: time.Hour}
	return New(repo, tokens, "http://frontend.test", WithGoogle(prov, false))
}

// TestGoogleLoginRedirectsWithStateCookie verifica que /auth/google/login fije la
// cookie de state y redirija a la URL de consentimiento con ese mismo state.
func TestGoogleLoginRedirectsWithStateCookie(t *testing.T) {
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, fakeGoogle{})
	rec := endpoint(app, "GET", "/auth/google/login", "", nil)
	if rec.Code != http.StatusFound {
		t.Fatalf("esperaba 302, got %d", rec.Code)
	}
	var state string
	for _, c := range rec.Result().Cookies() {
		if c.Name == googleStateCookie {
			state = c.Value
		}
	}
	if state == "" {
		t.Fatal("no se fijó la cookie de state")
	}
	loc := rec.Header().Get("Location")
	if !strings.Contains(loc, url.QueryEscape(state)) {
		t.Fatalf("la redirección no incluye el state: %s", loc)
	}
}

// TestGoogleCallbackCreatesAccount recorre el callback feliz: state válido ->
// identidad verificada -> cuenta creada -> redirección al frontend con token.
func TestGoogleCallbackCreatesAccount(t *testing.T) {
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-123", Email: "nuevo@example.com", EmailVerified: true, Name: "Nuevo Usuario",
	}}
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, prov)

	req := httptest.NewRequest("GET", "/auth/google/callback?code=abc&state=xyz", nil)
	req.AddCookie(&http.Cookie{Name: googleStateCookie, Value: "xyz"})
	rec := httptest.NewRecorder()
	app.ServeHTTP(rec, req)

	if rec.Code != http.StatusFound {
		t.Fatalf("esperaba 302, got %d: %s", rec.Code, rec.Body.String())
	}
	loc := rec.Header().Get("Location")
	if !strings.HasPrefix(loc, "http://frontend.test/auth/google/done#") {
		t.Fatalf("redirección inesperada: %s", loc)
	}
	frag := loc[strings.Index(loc, "#")+1:]
	vals, _ := url.ParseQuery(frag)
	if vals.Get("access_token") == "" {
		t.Fatalf("no se entregó access_token: %s", frag)
	}
	if vals.Get("error") != "" {
		t.Fatalf("no debía haber error: %s", vals.Get("error"))
	}
}

// TestGoogleCallbackRejectsBadState protege contra CSRF: cookie y query distintos.
func TestGoogleCallbackRejectsBadState(t *testing.T) {
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, fakeGoogle{})
	req := httptest.NewRequest("GET", "/auth/google/callback?code=abc&state=atacante", nil)
	req.AddCookie(&http.Cookie{Name: googleStateCookie, Value: "legitimo"})
	rec := httptest.NewRecorder()
	app.ServeHTTP(rec, req)

	loc := rec.Header().Get("Location")
	if !strings.Contains(loc, "error=state_invalido") {
		t.Fatalf("esperaba error de state, got: %s", loc)
	}
}

// TestGoogleCallbackRejectsUnverifiedEmail no acepta correos no verificados.
func TestGoogleCallbackRejectsUnverifiedEmail(t *testing.T) {
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-9", Email: "sinverificar@example.com", EmailVerified: false, Name: "X",
	}}
	app := newGoogleApp(&fakeRepo{byEmail: map[string]users.User{}}, prov)
	req := httptest.NewRequest("GET", "/auth/google/callback?code=abc&state=s", nil)
	req.AddCookie(&http.Cookie{Name: googleStateCookie, Value: "s"})
	rec := httptest.NewRecorder()
	app.ServeHTTP(rec, req)

	if !strings.Contains(rec.Header().Get("Location"), "error=correo_no_verificado") {
		t.Fatalf("esperaba rechazo por correo no verificado: %s", rec.Header().Get("Location"))
	}
}

// TestGoogleCallbackLinksExistingAccount verifica la vinculación por correo:
// una cuenta previa con el mismo email queda asociada a la identidad de Google.
func TestGoogleCallbackLinksExistingAccount(t *testing.T) {
	repo := &fakeRepo{byEmail: map[string]users.User{
		"existe@example.com": {ID: "user-1", Name: "Previo", Email: "existe@example.com", PasswordHash: "hash"},
	}}
	prov := fakeGoogle{identity: GoogleIdentity{
		Sub: "google-77", Email: "existe@example.com", EmailVerified: true, Name: "Previo Google",
	}}
	app := newGoogleApp(repo, prov)
	req := httptest.NewRequest("GET", "/auth/google/callback?code=c&state=s", nil)
	req.AddCookie(&http.Cookie{Name: googleStateCookie, Value: "s"})
	rec := httptest.NewRecorder()
	app.ServeHTTP(rec, req)

	if rec.Code != http.StatusFound {
		t.Fatalf("esperaba 302, got %d", rec.Code)
	}
	if len(repo.byEmail) != 1 {
		t.Fatalf("no debía crear una cuenta nueva: %d cuentas", len(repo.byEmail))
	}
}

// TestGoogleDisabledReturns404 confirma que sin credenciales el endpoint no existe.
func TestGoogleDisabledReturns404(t *testing.T) {
	tokens := security.TokenService{Secret: []byte(strings.Repeat("g", 40)), TTL: time.Hour}
	app := New(&fakeRepo{byEmail: map[string]users.User{}}, tokens, "http://frontend.test")
	rec := endpoint(app, "GET", "/auth/google/login", "", nil)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("sin Google esperaba 404, got %d", rec.Code)
	}
}
