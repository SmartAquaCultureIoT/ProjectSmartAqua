package main

import (
	"crypto/tls"
	"errors"
	"fmt"
	"log"
	"log/slog"
	"os"
	"strings"
	"time"

	mqtt "github.com/eclipse/paho.mqtt.golang"
)

const topicRoot = "smartaqua/v1/"

type MQTTConfig struct {
	Host, Port, User, Pass string
	TLS                    bool
}

type Bridge struct {
	c   mqtt.Client
	hub *Hub
}

func NewBridge(cfg MQTTConfig, hub *Hub) *Bridge {
	// Tampilkan error koneksi paho (mis. broker mati, port salah, tidak authorised)
	mqtt.ERROR = log.New(os.Stdout, "[paho ERROR] ", log.LstdFlags)
	mqtt.CRITICAL = log.New(os.Stdout, "[paho CRITICAL] ", log.LstdFlags)

	b := &Bridge{hub: hub}
	scheme := "tcp"
	if cfg.TLS {
		scheme = "tls"
	}
	opts := mqtt.NewClientOptions().
		AddBroker(fmt.Sprintf("%s://%s:%s", scheme, cfg.Host, cfg.Port)).
		SetClientID("smartaqua-gateway").
		SetUsername(cfg.User).
		SetPassword(cfg.Pass).
		SetKeepAlive(30 * time.Second).
		SetCleanSession(true).
		SetAutoReconnect(true).
		SetConnectRetry(true).
		SetConnectRetryInterval(5 * time.Second)
	if cfg.TLS {
		opts.SetTLSConfig(&tls.Config{MinVersion: tls.VersionTLS12})
	}
	opts.SetConnectionLostHandler(func(_ mqtt.Client, err error) {
		slog.Warn("MQTT terputus", "err", err)
	})
	opts.SetOnConnectHandler(func(c mqtt.Client) {
		slog.Info("MQTT terhubung")
		filters := map[string]byte{
			topicRoot + "+/telemetry": 0,
			topicRoot + "+/status":    1,
			topicRoot + "+/event":     1,
			topicRoot + "+/cmd/ack":   1,
		}
		if t := c.SubscribeMultiple(filters, b.onMessage); t.Wait() && t.Error() != nil {
			slog.Error("subscribe gagal", "err", t.Error())
		}
	})
	b.c = mqtt.NewClient(opts)
	return b
}

func (b *Bridge) Start()          { b.c.Connect() }
func (b *Bridge) Stop()           { b.c.Disconnect(250) }
func (b *Bridge) Connected() bool { return b.c.IsConnectionOpen() }

func (b *Bridge) onMessage(_ mqtt.Client, m mqtt.Message) {
	rest, ok := strings.CutPrefix(m.Topic(), topicRoot)
	if !ok {
		return
	}
	id, kind, ok := strings.Cut(rest, "/")
	if !ok {
		return
	}
	now := time.Now()
	switch kind {
	case "telemetry":
		b.hub.OnTelemetry(id, m.Payload(), now)
	case "status":
		b.hub.OnStatus(id, m.Payload(), now)
	case "event":
		b.hub.OnEvent(id, m.Payload(), now)
	case "cmd/ack":
		b.hub.OnAck(m.Payload())
	}
}

func (b *Bridge) PublishFeed(id, cmdID string, durationMS int) error {
	if !b.c.IsConnectionOpen() {
		return errors.New("broker tidak terhubung")
	}
	payload := fmt.Sprintf(`{"cmd_id":%q,"duration_ms":%d}`, cmdID, durationMS)
	t := b.c.Publish(topicRoot+id+"/cmd/feed", 1, false, payload)
	if !t.WaitTimeout(3 * time.Second) {
		return errors.New("publish timeout")
	}
	return t.Error()
}