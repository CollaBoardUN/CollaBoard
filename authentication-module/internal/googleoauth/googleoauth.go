// Package googleoauth implementa el flujo Authorization Code de Google
// (OAuth 2.0 / OpenID Connect) para el módulo de autenticación: construir la URL
// de consentimiento, canjear el "code" por tokens y leer la identidad del usuario.
//
// Los endpoints de Google son configurables (campos AuthURL, TokenURL, UserInfoURL)
// para que las pruebas los apunten a un servidor simulado sin salir a la red.
package googleoauth

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Endpoints por defecto de Google.
const (
	defaultAuthURL     = "https://accounts.google.com/o/oauth2/v2/auth"
	defaultTokenURL    = "https://oauth2.googleapis.com/token"
	defaultUserInfoURL = "https://openidconnect.googleapis.com/v1/userinfo"
)

// Identity es la información mínima del usuario que devuelve Google (claims OIDC).
type Identity struct {
	Sub           string `json:"sub"`
	Email         string `json:"email"`
	EmailVerified bool   `json:"email_verified"`
	Name          string `json:"name"`
	Picture       string `json:"picture"`
}

// Client encapsula las credenciales y los endpoints del proveedor.
type Client struct {
	ClientID     string
	ClientSecret string
	RedirectURL  string

	AuthURL     string
	TokenURL    string
	UserInfoURL string

	HTTP *http.Client
}

// New construye un cliente con los endpoints de producción de Google.
func New(clientID, clientSecret, redirectURL string) *Client {
	return &Client{
		ClientID:     clientID,
		ClientSecret: clientSecret,
		RedirectURL:  redirectURL,
		AuthURL:      defaultAuthURL,
		TokenURL:     defaultTokenURL,
		UserInfoURL:  defaultUserInfoURL,
		HTTP:         &http.Client{Timeout: 10 * time.Second},
	}
}

// AuthCodeURL arma la URL a la que se redirige al usuario para que consienta.
// El state viaja de ida y vuelta para proteger contra CSRF.
func (c *Client) AuthCodeURL(state string) string {
	q := url.Values{}
	q.Set("client_id", c.ClientID)
	q.Set("redirect_uri", c.RedirectURL)
	q.Set("response_type", "code")
	q.Set("scope", "openid email profile")
	q.Set("state", state)
	// Pide refresh offline nunca; aquí solo necesitamos la identidad una vez.
	q.Set("access_type", "online")
	q.Set("prompt", "select_account")
	return c.AuthURL + "?" + q.Encode()
}

type tokenResponse struct {
	AccessToken string `json:"access_token"`
	TokenType   string `json:"token_type"`
	Error       string `json:"error"`
	ErrorDesc   string `json:"error_description"`
}

// Exchange canjea el "code" recibido en el callback por un access token de Google
// y luego lo usa para leer la identidad del usuario en el endpoint userinfo.
func (c *Client) Exchange(ctx context.Context, code string) (Identity, error) {
	form := url.Values{}
	form.Set("code", code)
	form.Set("client_id", c.ClientID)
	form.Set("client_secret", c.ClientSecret)
	form.Set("redirect_uri", c.RedirectURL)
	form.Set("grant_type", "authorization_code")

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.TokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return Identity{}, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Accept", "application/json")

	var tok tokenResponse
	if err := c.doJSON(req, &tok); err != nil {
		return Identity{}, err
	}
	if tok.Error != "" {
		return Identity{}, fmt.Errorf("google token: %s", tok.Error)
	}
	if tok.AccessToken == "" {
		return Identity{}, errors.New("google token: respuesta sin access_token")
	}
	return c.userInfo(ctx, tok.AccessToken)
}

func (c *Client) userInfo(ctx context.Context, accessToken string) (Identity, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.UserInfoURL, nil)
	if err != nil {
		return Identity{}, err
	}
	req.Header.Set("Authorization", "Bearer "+accessToken)
	req.Header.Set("Accept", "application/json")

	var id Identity
	if err := c.doJSON(req, &id); err != nil {
		return Identity{}, err
	}
	if id.Sub == "" || id.Email == "" {
		return Identity{}, errors.New("google userinfo: faltan sub o email")
	}
	return id, nil
}

func (c *Client) doJSON(req *http.Request, out any) error {
	resp, err := c.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 64*1024))
	if err != nil {
		return err
	}
	if resp.StatusCode >= 400 {
		return fmt.Errorf("google respondió %d", resp.StatusCode)
	}
	return json.Unmarshal(body, out)
}
