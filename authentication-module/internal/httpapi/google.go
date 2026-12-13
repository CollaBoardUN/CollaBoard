package httpapi

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"net/http"
	"net/url"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/users"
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

const googleStateCookie = "cb_google_state"

// googleLogin inicia el flujo: fija una cookie con un state aleatorio y redirige
// al usuario a la pantalla de consentimiento de Google.
func (a *api) googleLogin(w http.ResponseWriter, r *http.Request) {
	if a.google == nil {
		fail(w, 404, "Inicio de sesión con Google no está habilitado")
		return
	}
	state, err := randomState()
	if err != nil {
		fail(w, 500, "No fue posible iniciar el flujo con Google")
		return
	}
	http.SetCookie(w, &http.Cookie{
		Name:     googleStateCookie,
		Value:    state,
		Path:     "/",
		MaxAge:   600,
		HttpOnly: true,
		Secure:   a.secureCookies,
		SameSite: http.SameSiteLaxMode,
	})
	w.Header().Set("Cache-Control", "no-store")
	http.Redirect(w, r, a.google.AuthCodeURL(state), http.StatusFound)
}

// googleCallback recibe el "code" de Google, valida el state, canjea la identidad,
// crea o vincula la cuenta y redirige al frontend con los tokens en el fragmento.
func (a *api) googleCallback(w http.ResponseWriter, r *http.Request) {
	if a.google == nil {
		fail(w, 404, "Inicio de sesión con Google no está habilitado")
		return
	}
	// Google informa errores (p. ej. el usuario canceló) en el query.
	if e := r.URL.Query().Get("error"); e != "" {
		a.redirectFrontendError(w, r, "google_"+sanitizeError(e))
		return
	}
	// Validación del state anti-CSRF: cookie y query deben coincidir.
	cookie, err := r.Cookie(googleStateCookie)
	state := r.URL.Query().Get("state")
	if err != nil || cookie.Value == "" || state == "" || !constantEqual(cookie.Value, state) {
		a.redirectFrontendError(w, r, "state_invalido")
		return
	}
	a.clearGoogleState(w)

	code := r.URL.Query().Get("code")
	if code == "" {
		a.redirectFrontendError(w, r, "sin_code")
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	id, err := a.google.Exchange(ctx, code)
	if err != nil {
		a.redirectFrontendError(w, r, "google_intercambio")
		return
	}
	// Solo aceptamos correos verificados por Google.
	if !id.EmailVerified {
		a.redirectFrontendError(w, r, "correo_no_verificado")
		return
	}
	email, ok := normalizeEmail(id.Email)
	if !ok {
		a.redirectFrontendError(w, r, "correo_invalido")
		return
	}
	name := strings.TrimSpace(id.Name)
	if name == "" || utf8.RuneCountInString(name) > 120 {
		name = email
	}

	user, err := a.repo.UpsertGoogle(ctx, id.Sub, name, email, id.Picture)
	if err != nil {
		a.redirectFrontendError(w, r, "cuenta_google")
		return
	}
	a.redirectFrontendSession(w, r, user)
}

// redirectFrontendSession emite el access token (+ refresh si hay store) y redirige
// al frontend con los tokens en el fragmento (#) para que no queden en logs de servidor.
func (a *api) redirectFrontendSession(w http.ResponseWriter, r *http.Request, u users.User) {
	access, err := a.tokens.Issue(u.ID, u.Name, u.Email)
	if err != nil {
		a.redirectFrontendError(w, r, "sesion")
		return
	}
	frag := url.Values{}
	frag.Set("access_token", access)
	frag.Set("token_type", "bearer")
	if a.sessions != nil {
		refresh, err := a.sessions.Create(r.Context(), u.ID, r.UserAgent())
		if err != nil {
			a.redirectFrontendError(w, r, "sesion")
			return
		}
		frag.Set("refresh_token", refresh)
	}
	w.Header().Set("Cache-Control", "no-store")
	http.Redirect(w, r, a.frontendURL+"/auth/google/done#"+frag.Encode(), http.StatusFound)
}

func (a *api) redirectFrontendError(w http.ResponseWriter, r *http.Request, reason string) {
	a.clearGoogleState(w)
	w.Header().Set("Cache-Control", "no-store")
	http.Redirect(w, r, a.frontendURL+"/auth/google/done#error="+url.QueryEscape(reason), http.StatusFound)
}

func (a *api) clearGoogleState(w http.ResponseWriter) {
	http.SetCookie(w, &http.Cookie{
		Name: googleStateCookie, Value: "", Path: "/", MaxAge: -1,
		HttpOnly: true, Secure: a.secureCookies, SameSite: http.SameSiteLaxMode,
	})
}

func randomState() (string, error) {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(b), nil
}

// constantEqual compara en tiempo constante para no filtrar el state por timing.
func constantEqual(a, b string) bool {
	if len(a) != len(b) {
		return false
	}
	var v byte
	for i := 0; i < len(a); i++ {
		v |= a[i] ^ b[i]
	}
	return v == 0
}

// sanitizeError deja solo caracteres seguros del código de error de Google.
func sanitizeError(s string) string {
	if len(s) > 40 {
		s = s[:40]
	}
	out := make([]rune, 0, len(s))
	for _, r := range s {
		if r == '_' || r == '-' || (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') {
			out = append(out, r)
		}
	}
	return string(out)
}
