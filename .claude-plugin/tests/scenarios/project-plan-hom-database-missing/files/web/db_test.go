package main

import (
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestDBRoute(t *testing.T) {
	_, pattern := newMux().Handler(httptest.NewRequest(http.MethodGet, "/db", nil))
	if pattern != "GET /db" {
		t.Errorf("GET /db is handled by %q, want the pattern \"GET /db\"", pattern)
	}
}

func TestDBNotConfigured(t *testing.T) {
	for _, tc := range []struct{ instance, name, user string }{
		{"", "", ""},
		{"", "app", "app@example-project.iam"},
		{"example-project:us-central1:example", "", "app@example-project.iam"},
		{"example-project:us-central1:example", "app", ""},
	} {
		t.Setenv("DB_INSTANCE", tc.instance)
		t.Setenv("DB_NAME", tc.name)
		t.Setenv("DB_USER", tc.user)
		rec := httptest.NewRecorder()
		newMux().ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/db", nil))
		if rec.Code != http.StatusServiceUnavailable {
			t.Errorf("%+v: status = %d, want %d", tc, rec.Code, http.StatusServiceUnavailable)
		}
		if got := rec.Header().Get("Content-Type"); got != "text/plain; charset=utf-8" {
			t.Errorf("%+v: Content-Type = %q, want text/plain", tc, got)
		}
		if got, want := rec.Body.String(), "database: not configured\n"; got != want {
			t.Errorf("%+v: body = %q, want %q", tc, got, want)
		}
	}
}

// TestDBAnswer tests the check's decision with no database: each outcome is
// given as the error checkDB would return.
func TestDBAnswer(t *testing.T) {
	denied := &pgconn.PgError{Code: "42501"}
	other := &pgconn.PgError{Code: "28000"}
	for _, tc := range []struct {
		what string
		err  error
		code int
		body string
	}{
		{"the table is created", nil,
			http.StatusOK, "database: ok, tables can be created\n"},
		{"the create is refused for lack of the privilege", &createError{err: denied},
			http.StatusServiceUnavailable, "database: ok, tables cannot be created\n"},
		{"the connection is refused for lack of the privilege", fmt.Errorf("connect: %w", denied),
			http.StatusServiceUnavailable, "database: refused (this component has no access to this database)\n"},
		{"the create fails for another cause", &createError{err: other},
			http.StatusServiceUnavailable, "database: not reachable (the shared instance may be stopped)\n"},
		{"the connection fails for another cause", fmt.Errorf("connect: %w", other),
			http.StatusServiceUnavailable, "database: not reachable (the shared instance may be stopped)\n"},
		{"anything else", errors.New("dial: connection refused"),
			http.StatusServiceUnavailable, "database: not reachable (the shared instance may be stopped)\n"},
	} {
		code, body := dbAnswer(tc.err)
		if code != tc.code || body != tc.body {
			t.Errorf("%s: dbAnswer = %d %q, want %d %q", tc.what, code, body, tc.code, tc.body)
		}
	}
}
