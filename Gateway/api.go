package main

import (
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"regexp"
	"time"
)

var idRe = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, code int, msg string) {
	writeJSON(w, code, map[string]string{"error": msg})
}

// cmd_id maksimal 31 karakter (buffer firmware); 16 hex cukup.
func newCmdID() string {
	b := make([]byte, 8)
	rand.Read(b)
	return hex.EncodeToString(b)
}

func NewAPI(h *Hub, b *Bridge, apiKey string) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"ok": true, "mqtt": b.Connected()})
	})
	mux.HandleFunc("GET /devices", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, h.Devices())
	})
	mux.HandleFunc("GET /devices/{id}/latest", func(w http.ResponseWriter, r *http.Request) {
		d, ok := h.Device(r.PathValue("id"))
		if !ok || d.Last == nil {
			writeErr(w, 404, "belum ada telemetri")
			return
		}
		writeJSON(w, 200, d.Last)
	})
	mux.HandleFunc("GET /devices/{id}/stats", func(w http.ResponseWriter, r *http.Request) {
		d, ok := h.Device(r.PathValue("id"))
		if !ok {
			writeErr(w, 404, "device tidak dikenal")
			return
		}
		writeJSON(w, 200, d.Stats)
	})
	mux.HandleFunc("POST /devices/{id}/feed", func(w http.ResponseWriter, r *http.Request) {
		id := r.PathValue("id")
		if !idRe.MatchString(id) {
			writeErr(w, 400, "device_id tidak valid")
			return
		}
		if _, ok := h.Device(id); !ok {
			writeErr(w, 404, "device belum pernah terlihat")
			return
		}
		var req struct {
			DurationMS int `json:"duration_ms"`
		}
		r.Body = http.MaxBytesReader(w, r.Body, 1<<10)
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeErr(w, 400, "body harus JSON {\"duration_ms\":n}")
			return
		}
		if req.DurationMS < 500 || req.DurationMS > 10000 {
			writeErr(w, 400, "duration_ms harus 500-10000")
			return
		}

		cmdID := newCmdID()
		ch, cancel := h.Wait(cmdID)
		defer cancel()
		start := time.Now()
		if err := b.PublishFeed(id, cmdID, req.DurationMS); err != nil {
			writeErr(w, 502, err.Error())
			return
		}
		select {
		case ack := <-ch:
			rtt := time.Since(start)
			h.RecordRTT(id, rtt)
			code := 200
			if !ack.OK {
				code = 409
			}
			writeJSON(w, code, map[string]any{"cmd_id": cmdID, "ok": ack.OK, "error": ack.Error, "rtt_ms": rtt.Milliseconds()})
		case <-time.After(5 * time.Second):
			writeErr(w, 504, "tidak ada ack dari device")
		case <-r.Context().Done():
		}
	})

	return auth(apiKey, mux)
}

func auth(key string, next http.Handler) http.Handler {
	if key == "" {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/healthz" &&
			subtle.ConstantTimeCompare([]byte(r.Header.Get("X-API-Key")), []byte(key)) != 1 {
			writeErr(w, 401, "API key salah")
			return
		}
		next.ServeHTTP(w, r)
	})
}
