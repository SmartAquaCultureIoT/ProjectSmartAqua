package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	store, err := NewCSVStore(env("DATA_DIR", "data"))
	if err != nil {
		slog.Error("buka store gagal", "err", err)
		os.Exit(1)
	}
	defer store.Close()

	hub := NewHub(store)
	tlsOn := env("MQTT_TLS", "0") == "1" || env("MQTT_TLS", "0") == "true"
	bridge := NewBridge(MQTTConfig{
		Host: env("MQTT_BROKER", "localhost"),
		Port: env("MQTT_PORT", "1883"),
		User: os.Getenv("MQTT_USER"),
		Pass: os.Getenv("MQTT_PASS"),
		TLS:  tlsOn,
	}, hub)
	bridge.Start()
	defer bridge.Stop()

	apiKey := os.Getenv("API_KEY")
	if apiKey == "" {
		slog.Warn("API_KEY kosong: REST API terbuka tanpa autentikasi")
	}
	srv := &http.Server{
		Addr:              env("HTTP_ADDR", ":8080"),
		Handler:           NewAPI(hub, bridge, apiKey),
		ReadHeaderTimeout: 5 * time.Second,
	}
	go func() {
		slog.Info("REST API", "addr", srv.Addr)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			slog.Error("HTTP berhenti", "err", err)
			stop()
		}
	}()

	<-ctx.Done()
	shutdown, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	srv.Shutdown(shutdown)
}
