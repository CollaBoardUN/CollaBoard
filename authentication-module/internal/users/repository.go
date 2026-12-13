package users

import (
	"context"
	"database/sql"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

var ErrEmailTaken = errors.New("correo ya registrado")

type User struct {
	ID           string    `json:"id"`
	Name         string    `json:"name"`
	Email        string    `json:"email"`
	PasswordHash string    `json:"-"`
	AvatarURL    string    `json:"avatar_url,omitempty"`
	CreatedAt    time.Time `json:"created_at"`
}

type Repository interface {
	Create(context.Context, string, string, string) (User, error)
	ByEmail(context.Context, string) (User, error)
	ByID(context.Context, string) (User, error)
	// UpsertGoogle crea o vincula una cuenta a partir de una identidad de Google.
	UpsertGoogle(ctx context.Context, sub, name, email, avatarURL string) (User, error)
}

type PostgresRepository struct{ DB *sql.DB }

func (r PostgresRepository) Create(ctx context.Context, name, email, hash string) (User, error) {
	u := User{Name: name, Email: email, PasswordHash: hash}
	err := r.DB.QueryRowContext(ctx,
		`INSERT INTO auth.users (name,email,password_hash) VALUES ($1,$2,$3) RETURNING id::text,created_at`,
		name, email, hash).Scan(&u.ID, &u.CreatedAt)
	if err != nil {
		var pg *pgconn.PgError
		if errors.As(err, &pg) && pg.Code == "23505" {
			return User{}, ErrEmailTaken
		}
		return User{}, err
	}
	return u, nil
}
func (r PostgresRepository) ByEmail(ctx context.Context, email string) (User, error) {
	return scanUser(r.DB.QueryRowContext(ctx,
		`SELECT id::text,name,email,password_hash,avatar_url,created_at FROM auth.users WHERE email=$1`, email))
}
func (r PostgresRepository) ByID(ctx context.Context, id string) (User, error) {
	return scanUser(r.DB.QueryRowContext(ctx,
		`SELECT id::text,name,email,password_hash,avatar_url,created_at FROM auth.users WHERE id::text=$1`, id))
}

// UpsertGoogle resuelve una identidad de Google en tres casos, en una sola transacción:
//  1. Ya existe una cuenta con ese google_sub -> actualiza nombre/avatar y la devuelve.
//  2. Existe una cuenta con el mismo email (registro previo por contraseña) -> le
//     vincula el google_sub (vinculación por correo, confirmada por el equipo).
//  3. No existe ninguna -> crea una cuenta nueva solo-Google (sin contraseña).
func (r PostgresRepository) UpsertGoogle(ctx context.Context, sub, name, email, avatarURL string) (User, error) {
	tx, err := r.DB.BeginTx(ctx, nil)
	if err != nil {
		return User{}, err
	}
	defer tx.Rollback() //nolint:errcheck // no-op si ya se hizo commit

	// Caso 1: por google_sub.
	u, err := scanUser(tx.QueryRowContext(ctx,
		`UPDATE auth.users SET name=$2, avatar_url=COALESCE(NULLIF($3,''),avatar_url), updated_at=NOW()
		   WHERE google_sub=$1
		 RETURNING id::text,name,email,password_hash,avatar_url,created_at`,
		sub, name, avatarURL))
	if err == nil {
		return u, tx.Commit()
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return User{}, err
	}

	// Caso 2: vincular a una cuenta existente con el mismo correo.
	u, err = scanUser(tx.QueryRowContext(ctx,
		`UPDATE auth.users SET google_sub=$1, avatar_url=COALESCE(NULLIF($3,''),avatar_url), updated_at=NOW()
		   WHERE email=$2 AND google_sub IS NULL
		 RETURNING id::text,name,email,password_hash,avatar_url,created_at`,
		sub, email, avatarURL))
	if err == nil {
		return u, tx.Commit()
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return User{}, err
	}

	// Caso 3: crear cuenta nueva solo-Google (password_hash NULL).
	u, err = scanUser(tx.QueryRowContext(ctx,
		`INSERT INTO auth.users (name,email,google_sub,avatar_url)
		 VALUES ($1,$2,$3,NULLIF($4,''))
		 RETURNING id::text,name,email,password_hash,avatar_url,created_at`,
		name, email, sub, avatarURL))
	if err != nil {
		var pg *pgconn.PgError
		if errors.As(err, &pg) && pg.Code == "23505" {
			// Carrera: otra petición acaba de crear/vincular este sub o email.
			return User{}, ErrEmailTaken
		}
		return User{}, err
	}
	return u, tx.Commit()
}

func scanUser(row rowScanner) (User, error) {
	var u User
	var hash, avatar sql.NullString
	err := row.Scan(&u.ID, &u.Name, &u.Email, &hash, &avatar, &u.CreatedAt)
	u.PasswordHash = hash.String
	u.AvatarURL = avatar.String
	return u, err
}

// rowScanner abstrae *sql.Row para reutilizar scanUser con filas de la conexión o de una transacción.
type rowScanner interface {
	Scan(dest ...any) error
}
