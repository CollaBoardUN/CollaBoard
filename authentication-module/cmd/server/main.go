package main

import (
	"context"
	"errors"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/config"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/database"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/googleoauth"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/httpapi"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/security"
	"github.com/CollaBoardUN/CollaBoard/authentication-module/internal/users"
)

// googleAdapter conecta el cliente de googleoauth con la interfaz que espera httpapi,
// traduciendo googleoauth.Identity al tipo interno del paquete httpapi.
type googleAdapter struct{ c *googleoauth.Client }

func (g googleAdapter) AuthCodeURL(state string) string { return g.c.AuthCodeURL(state) }
func (g googleAdapter) Exchange(ctx context.Context, code string) (httpapi.GoogleIdentity, error) {
	id, err := g.c.Exchange(ctx, code)
	if err != nil {
		return httpapi.GoogleIdentity{}, err
	}
	return httpapi.GoogleIdentity{
		Sub: id.Sub, Email: id.Email, EmailVerified: id.EmailVerified,
		Name: id.Name, Picture: id.Picture,
	}, nil
}

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	db, err := database.Open(ctx, cfg.DatabaseURL)
	cancel()
	if err != nil {
		log.Fatal(err)
	}
	defer db.Close()
	repo := users.PostgresRepository{DB: db}
	tokens := security.TokenService{Secret: []byte(cfg.JWTSecret), TTL: cfg.TokenTTL}
	opts := []httpapi.Option{httpapi.WithSessions(security.RefreshStore{DB: db, TTL: cfg.RefreshTTL})}
	if cfg.Google.Enabled() {
		gc := googleoauth.New(cfg.Google.ClientID, cfg.Google.ClientSecret, cfg.Google.RedirectURL)
		secure := strings.HasPrefix(cfg.Google.RedirectURL, "https://")
		opts = append(opts, httpapi.WithGoogle(googleAdapter{gc}, secure))
		log.Printf("inicio de sesión con Google habilitado")
	}
	server := &http.Server{Addr: ":" + cfg.Port, Handler: httpapi.New(repo, tokens, cfg.FrontendURL, opts...), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 30 * time.Second, IdleTimeout: 60 * time.Second}
	stop, shutdown := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer shutdown()
	go func() {
		<-stop.Done()
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = server.Shutdown(ctx)
	}()
	log.Printf("authentication-module escuchando en :%s", cfg.Port)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}
