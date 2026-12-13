package googleoauth

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// TestExchangeHappyPath simula los endpoints token y userinfo de Google y verifica
// que Exchange canjee el code y devuelva la identidad del usuario.
func TestExchangeHappyPath(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/token", func(w http.ResponseWriter, r *http.Request) {
		if err := r.ParseForm(); err != nil {
			t.Errorf("form inválido: %v", err)
		}
		if r.Form.Get("code") != "the-code" || r.Form.Get("grant_type") != "authorization_code" {
			t.Errorf("parámetros inesperados: %v", r.Form)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"access_token":"at-123","token_type":"Bearer"}`))
	})
	mux.HandleFunc("/userinfo", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer at-123" {
			t.Errorf("Authorization inesperada: %s", r.Header.Get("Authorization"))
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"sub":"s-1","email":"a@b.com","email_verified":true,"name":"A B","picture":"http://img"}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	c := New("cid", "secret", "http://localhost/callback")
	c.TokenURL = srv.URL + "/token"
	c.UserInfoURL = srv.URL + "/userinfo"

	id, err := c.Exchange(context.Background(), "the-code")
	if err != nil {
		t.Fatalf("Exchange falló: %v", err)
	}
	if id.Sub != "s-1" || id.Email != "a@b.com" || !id.EmailVerified {
		t.Fatalf("identidad inesperada: %+v", id)
	}
}

// TestExchangeTokenError propaga un error cuando Google rechaza el code.
func TestExchangeTokenError(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"error":"invalid_grant"}`))
	}))
	defer srv.Close()

	c := New("cid", "secret", "http://localhost/callback")
	c.TokenURL = srv.URL
	if _, err := c.Exchange(context.Background(), "bad"); err == nil {
		t.Fatal("esperaba error por invalid_grant")
	}
}

// TestAuthCodeURL arma la URL de consentimiento con los parámetros correctos.
func TestAuthCodeURL(t *testing.T) {
	c := New("mi-cliente", "secret", "http://localhost/callback")
	got := c.AuthCodeURL("estado-1")
	for _, want := range []string{"client_id=mi-cliente", "response_type=code", "state=estado-1", "scope=openid+email+profile"} {
		if !strings.Contains(got, want) {
			t.Errorf("la URL no contiene %q: %s", want, got)
		}
	}
}
