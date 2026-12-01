// Experimental Fedora frontend; serves the shared UI using PostgreSQL.
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"math"
	"net"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	_ "github.com/lib/pq"
)

var palette = []string{"#e5484d", "#f2820c", "#2fa45a", "#0aa2b0", "#3b6ef0", "#8b5cf6", "#d6409f", "#b45309"}

type app struct {
	db        *sql.DB
	infraPath string
	mu        sync.Mutex
	infra     map[string]any
}

type stop struct {
	ID        int64   `json:"id"`
	Name      string  `json:"name"`
	X         float64 `json:"x"`
	Y         float64 `json:"y"`
	Color     string  `json:"color"`
	URL       *string `json:"url"`
	CreatedAt string  `json:"created_at"`
}

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func reply(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if value != nil {
		_ = json.NewEncoder(w).Encode(value)
	}
}

func (a *app) platform() map[string]any {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.infra == nil || a.infra["source"] == "pending" {
		data, err := os.ReadFile(a.infraPath)
		var value map[string]any
		if err == nil {
			err = json.Unmarshal(data, &value)
		}
		if err != nil || value == nil {
			value = map[string]any{"platform": "Detecting...", "source": "pending"}
		}
		a.infra = value
	}
	return a.infra
}

type scanner interface{ Scan(...any) error }

func scanStop(row scanner) (stop, error) {
	var s stop
	var created time.Time
	err := row.Scan(&s.ID, &s.Name, &s.X, &s.Y, &s.Color, &s.URL, &created)
	s.CreatedAt = created.UTC().Format("2006-01-02T15:04:05.000Z")
	return s, err
}

const columns = "id, name, x, y, color, url, created_at"

func (a *app) list(ctx context.Context) ([]stop, error) {
	rows, err := a.db.QueryContext(ctx, "SELECT "+columns+" FROM stops ORDER BY id ASC")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	result := []stop{}
	for rows.Next() {
		s, err := scanStop(rows)
		if err != nil {
			return nil, err
		}
		result = append(result, s)
	}
	return result, rows.Err()
}

// Match the UI's numbers and the numeric strings accepted by the Node API.
func coordinate(v any) (float64, bool) {
	var n float64
	switch v := v.(type) {
	case float64:
		n = v
	case string:
		var err error
		if strings.TrimSpace(v) != "" {
			n, err = strconv.ParseFloat(strings.TrimSpace(v), 64)
		}
		if err != nil {
			return 0, false
		}
	case nil:
		n = 0
	case bool:
		if v {
			n = 1
		}
	default:
		return 0, false
	}
	return n, !math.IsNaN(n) && !math.IsInf(n, 0)
}

func (a *app) handler(public string) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/infra", func(w http.ResponseWriter, r *http.Request) {
		reply(w, 200, a.platform())
	})
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		if err := a.db.PingContext(r.Context()); err != nil {
			reply(w, 503, map[string]any{"status": "error", "database": "disconnected", "message": err.Error()})
			return
		}
		reply(w, 200, map[string]string{"status": "ok", "database": "connected"})
	})
	for _, path := range []string{"/api/stops", "/db"} {
		mux.HandleFunc("GET "+path, func(w http.ResponseWriter, r *http.Request) {
			rows, err := a.list(r.Context())
			if err != nil {
				if r.URL.Path == "/db" {
					reply(w, 503, map[string]string{"status": "error", "message": err.Error()})
				} else {
					reply(w, 500, map[string]string{"error": err.Error()})
				}
				return
			}
			if r.URL.Path == "/db" {
				reply(w, 200, map[string]any{"status": "ok", "count": len(rows), "rows": rows})
			} else {
				reply(w, 200, rows)
			}
		})
	}
	mux.HandleFunc("POST /api/stops", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 100*1024))
		if err := decoder.Decode(&body); err != nil {
			reply(w, 400, map[string]string{"error": "Invalid JSON"})
			return
		}
		if err := decoder.Decode(new(any)); err != io.EOF {
			reply(w, 400, map[string]string{"error": "Invalid JSON"})
			return
		}
		name, _ := body["name"].(string)
		name = strings.TrimSpace(name)
		if name == "" {
			reply(w, 400, map[string]string{"error": "Name is required"})
			return
		}
		x, xok := coordinate(body["x"])
		y, yok := coordinate(body["y"])
		_, hasX := body["x"]
		_, hasY := body["y"]
		if !xok || !yok || !hasX || !hasY {
			reply(w, 400, map[string]string{"error": "x and y must be numbers"})
			return
		}
		x = math.Max(2, math.Min(98, x))
		y = math.Max(4, math.Min(95, y))
		var id int64
		if err := a.db.QueryRowContext(r.Context(), "SELECT nextval(pg_get_serial_sequence('stops', 'id'))").Scan(&id); err != nil {
			reply(w, 500, map[string]string{"error": err.Error()})
			return
		}
		var platform any
		if p, _ := a.platform()["platform"].(string); p != "" {
			platform = p
		}
		s, err := scanStop(a.db.QueryRowContext(r.Context(), "INSERT INTO stops (id,name,x,y,color,url) VALUES ($1,$2,$3,$4,$5,$6) RETURNING "+columns,
			id, name, x, y, palette[(id-1)%int64(len(palette))], platform))
		if err != nil {
			reply(w, 500, map[string]string{"error": err.Error()})
			return
		}
		reply(w, 201, s)
	})
	mux.HandleFunc("DELETE /api/stops/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
		if err != nil {
			reply(w, 400, map[string]string{"error": "Invalid id"})
			return
		}
		result, err := a.db.ExecContext(r.Context(), "DELETE FROM stops WHERE id=$1", id)
		if err != nil {
			reply(w, 500, map[string]string{"error": err.Error()})
			return
		}
		n, err := result.RowsAffected()
		if err != nil {
			reply(w, 500, map[string]string{"error": err.Error()})
			return
		}
		if n == 0 {
			reply(w, 404, map[string]string{"error": "Stop not found"})
			return
		}
		w.WriteHeader(http.StatusNoContent)
	})
	mux.Handle("GET /", http.FileServer(http.Dir(public)))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
		defer cancel()
		mux.ServeHTTP(w, r.WithContext(ctx))
	})
}

func main() {
	u := url.URL{Scheme: "postgres", User: url.UserPassword(env("DB_USER", "todo"), env("DB_PASSWORD", "todo")),
		Host: net.JoinHostPort(env("DB_HOST", "pw-backend-svc"), env("DB_PORT", "5432")), Path: "/" + env("DB_NAME", "todo")}
	q := u.Query()
	q.Set("connect_timeout", "2")
	q.Set("sslmode", "disable")
	if os.Getenv("DB_SSL") == "true" {
		q.Set("sslmode", "require")
	}
	u.RawQuery = q.Encode()
	db, err := sql.Open("postgres", u.String())
	if err != nil {
		log.Fatal(err)
	}
	defer db.Close()
	db.SetMaxOpenConns(10)
	db.SetMaxIdleConns(2)
	db.SetConnMaxIdleTime(time.Minute)
	a := &app{db: db, infraPath: env("INFRA_FILE", "/run/portable-infra")}
	server := &http.Server{Addr: ":" + env("PORT", "8080"), Handler: a.handler(env("PUBLIC_DIR", "/opt/portable-workload/public")),
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 15 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second}
	fmt.Println("Portable Workload Go evaluation listening on", server.Addr)
	log.Fatal(server.ListenAndServe())
}
