package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"time"

	"cloud.google.com/go/cloudsqlconn"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// dbTimeout bounds the whole check: the dialer, the connection and the queries.
const dbTimeout = 5 * time.Second

// sqlInsufficientPrivilege is PostgreSQL's SQLSTATE for a missing privilege.
const sqlInsufficientPrivilege = "42501"

// dbCheck answers GET /db: whether the component reaches its database and may create
// tables in it. Only "database: ok, tables can be created" answers 200: what does not
// prove both is not a success.
// DB_INSTANCE is the instance's connection name (project:region:instance),
// DB_NAME the database and DB_USER the service account's database user.
// The connection uses automatic IAM database authentication as the service's
// own account. The cause of a failure goes to the log, never to the page.
func dbCheck(w http.ResponseWriter, r *http.Request) {
	instance := os.Getenv("DB_INSTANCE")
	name := os.Getenv("DB_NAME")
	user := os.Getenv("DB_USER")
	if instance == "" || name == "" || user == "" {
		writeTextStatus(w, http.StatusServiceUnavailable, "database: not configured\n")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), dbTimeout)
	defer cancel()
	err := checkDB(ctx, instance, name, user)
	if err != nil {
		log.Printf("database check: %v", err)
	}
	code, body := dbAnswer(err)
	writeTextStatus(w, code, body)
}

// dbAnswer decides the check's answer from the error of checkDB alone.
func dbAnswer(err error) (int, string) {
	if err == nil {
		return http.StatusOK, "database: ok, tables can be created\n"
	}
	var pgErr *pgconn.PgError
	denied := errors.As(err, &pgErr) && pgErr.Code == sqlInsufficientPrivilege
	var create *createError
	switch {
	case denied && errors.As(err, &create):
		return http.StatusServiceUnavailable, "database: ok, tables cannot be created\n"
	case denied:
		return http.StatusServiceUnavailable, "database: refused (this component has no access to this database)\n"
	default:
		return http.StatusServiceUnavailable, "database: not reachable (the shared instance may be stopped)\n"
	}
}

// createError is an error of the check's CREATE TABLE, apart from one of the
// connection or of SELECT 1.
type createError struct{ err error }

func (e *createError) Error() string { return "create table: " + e.err.Error() }

func (e *createError) Unwrap() error { return e.err }

// checkDB opens one connection to the database through the Cloud SQL
// connector, runs checkConn on it and closes the connection and the dialer.
// The refresh is lazy, as Cloud Run throttles the CPU outside a request. The
// built-in metrics are off: their export would need a role the service does
// not have, and closing the dialer would wait for their flush.
func checkDB(ctx context.Context, instance, name, user string) error {
	d, err := cloudsqlconn.NewDialer(ctx,
		cloudsqlconn.WithIAMAuthN(),
		cloudsqlconn.WithLazyRefresh(),
		cloudsqlconn.WithRefreshTimeout(dbTimeout),
		cloudsqlconn.WithBuiltInMetrics(false),
	)
	if err != nil {
		return err
	}
	defer d.Close()
	cfg, err := pgx.ParseConfig("sslmode=disable")
	if err != nil {
		return err
	}
	cfg.User = user
	cfg.Database = name
	cfg.DialFunc = func(ctx context.Context, _, _ string) (net.Conn, error) {
		return d.Dial(ctx, instance)
	}
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		return err
	}
	defer conn.Close(ctx)
	return checkConn(ctx, conn)
}

// checkConn runs SELECT 1. Then, in a transaction, it creates a table of the
// check's own, with a random ending so that no table of the component can
// clash, and rolls the transaction back. Nothing is ever committed, so nothing
// is left whatever happens.
func checkConn(ctx context.Context, conn *pgx.Conn) error {
	var one int
	if err := conn.QueryRow(ctx, "SELECT 1").Scan(&one); err != nil {
		return err
	}
	table, err := checkTable()
	if err != nil {
		return err
	}
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	// Rolled back on every path: the table never outlives the check.
	defer func() { _ = tx.Rollback(ctx) }()
	if _, err := tx.Exec(ctx, "CREATE TABLE public."+table+" (id integer)"); err != nil {
		return &createError{err: err}
	}
	return nil
}

// checkTable is the name of the check's table: a prefix of its own and a
// random ending, in lower case, so that it needs no quoting.
func checkTable() (string, error) {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return "aleogr_db_check_" + hex.EncodeToString(b), nil
}

func writeTextStatus(w http.ResponseWriter, code int, body string) {
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(code)
	if _, err := io.WriteString(w, body); err != nil {
		log.Printf("write response: %v", err)
	}
}
