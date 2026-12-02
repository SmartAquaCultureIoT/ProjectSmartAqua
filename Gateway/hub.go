package main

import (
	"encoding/json"
	"log/slog"
	"sort"
	"sync"
	"time"
)

type Telemetry struct {
	DeviceID      string    `json:"device_id"`
	Seq           uint32    `json:"seq"`
	UptimeMS      uint64    `json:"uptime_ms"`
	TemperatureC  *float64  `json:"temperature_c"`
	TurbidityNTU  float64   `json:"turbidity_ntu"`
	Alert         bool      `json:"alert"`
	FeedingActive bool      `json:"feeding_active"`
	FW            string    `json:"fw"`
	TS            time.Time `json:"ts"` // waktu terima di gateway
}

type Stats struct {
	Received  uint64  `json:"received"`
	Lost      uint64  `json:"lost"`
	LossPct   float64 `json:"loss_pct"`
	Reboots   uint64  `json:"reboots"`
	LastGapMS int64   `json:"last_gap_ms"`
	MaxGapMS  int64   `json:"max_gap_ms"`
	LastRTTMS int64   `json:"last_cmd_rtt_ms"`
	MaxRTTMS  int64   `json:"max_cmd_rtt_ms"`

	haveLast   bool
	lastSeq    uint32
	lastUptime uint64
	lastAt     time.Time
}

// observe menghitung packet loss dari selisih seq dan mendeteksi reboot dari uptime yang turun.
func (s *Stats) observe(seq uint32, uptime uint64, now time.Time) {
	s.Received++
	if s.haveLast {
		gap := now.Sub(s.lastAt).Milliseconds()
		s.LastGapMS = gap
		if gap > s.MaxGapMS {
			s.MaxGapMS = gap
		}
		switch {
		case uptime < s.lastUptime:
			s.Reboots++
		case seq > s.lastSeq+1:
			s.Lost += uint64(seq - s.lastSeq - 1)
		}
		if uptime >= s.lastUptime && seq <= s.lastSeq {
			return // duplikat / tidak berurutan: baseline tidak digeser
		}
	}
	s.haveLast, s.lastSeq, s.lastUptime, s.lastAt = true, seq, uptime, now
	if total := s.Received + s.Lost; total > 0 {
		s.LossPct = float64(s.Lost) * 100 / float64(total)
	}
}

type Device struct {
	ID        string          `json:"device_id"`
	Online    bool            `json:"online"`
	FW        string          `json:"fw,omitempty"`
	IP        string          `json:"ip,omitempty"`
	LastSeen  time.Time       `json:"last_seen"`
	Last      *Telemetry      `json:"last_telemetry,omitempty"`
	LastEvent json.RawMessage `json:"last_event,omitempty"`
	Stats     Stats           `json:"stats"`
}

type Ack struct {
	CmdID string  `json:"cmd_id"`
	OK    bool    `json:"ok"`
	Error *string `json:"error"`
}

type Hub struct {
	mu      sync.RWMutex
	devices map[string]*Device
	store   Store

	wmu     sync.Mutex
	waiters map[string]chan Ack
}

func NewHub(s Store) *Hub {
	return &Hub{devices: map[string]*Device{}, store: s, waiters: map[string]chan Ack{}}
}

func (h *Hub) device(id string) *Device { // pemanggil memegang h.mu
	d, ok := h.devices[id]
	if !ok {
		d = &Device{ID: id}
		h.devices[id] = d
	}
	return d
}

func (h *Hub) OnTelemetry(id string, payload []byte, now time.Time) {
	var t Telemetry
	if err := json.Unmarshal(payload, &t); err != nil {
		slog.Warn("telemetry rusak", "device", id, "err", err)
		return
	}
	t.DeviceID, t.TS = id, now
	h.mu.Lock()
	d := h.device(id)
	d.Last, d.LastSeen = &t, now
	d.Stats.observe(t.Seq, t.UptimeMS, now)
	h.mu.Unlock()
	if err := h.store.WriteTelemetry(t); err != nil {
		slog.Error("simpan telemetry gagal", "err", err)
	}
}

func (h *Hub) OnStatus(id string, payload []byte, now time.Time) {
	var s struct {
		State string `json:"state"`
		FW    string `json:"fw"`
		IP    string `json:"ip"`
	}
	if err := json.Unmarshal(payload, &s); err != nil {
		slog.Warn("status rusak", "device", id, "err", err)
		return
	}
	h.mu.Lock()
	d := h.device(id)
	d.Online = s.State == "online"
	if s.FW != "" {
		d.FW = s.FW
	}
	if s.IP != "" {
		d.IP = s.IP
	}
	d.LastSeen = now
	h.mu.Unlock()
	slog.Info("status", "device", id, "state", s.State)
}

func (h *Hub) OnEvent(id string, payload []byte, now time.Time) {
	if !json.Valid(payload) {
		slog.Warn("event rusak", "device", id)
		return
	}
	h.mu.Lock()
	d := h.device(id)
	d.LastEvent = append(json.RawMessage(nil), payload...)
	d.LastSeen = now
	h.mu.Unlock()
	slog.Info("event", "device", id, "payload", string(payload))
}

func (h *Hub) OnAck(payload []byte) {
	var a Ack
	if err := json.Unmarshal(payload, &a); err != nil || a.CmdID == "" {
		return
	}
	h.wmu.Lock()
	ch := h.waiters[a.CmdID]
	h.wmu.Unlock()
	if ch != nil {
		select {
		case ch <- a:
		default:
		}
	}
}

// Wait mendaftarkan penunggu ack untuk cmdID; panggil cancel setelah selesai.
func (h *Hub) Wait(cmdID string) (<-chan Ack, func()) {
	ch := make(chan Ack, 1)
	h.wmu.Lock()
	h.waiters[cmdID] = ch
	h.wmu.Unlock()
	return ch, func() {
		h.wmu.Lock()
		delete(h.waiters, cmdID)
		h.wmu.Unlock()
	}
}

func (h *Hub) RecordRTT(id string, rtt time.Duration) {
	ms := rtt.Milliseconds()
	h.mu.Lock()
	defer h.mu.Unlock()
	if d, ok := h.devices[id]; ok {
		d.Stats.LastRTTMS = ms
		if ms > d.Stats.MaxRTTMS {
			d.Stats.MaxRTTMS = ms
		}
	}
}

func (h *Hub) Device(id string) (Device, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	d, ok := h.devices[id]
	if !ok {
		return Device{}, false
	}
	return *d, true
}

func (h *Hub) Devices() []Device {
	h.mu.RLock()
	out := make([]Device, 0, len(h.devices))
	for _, d := range h.devices {
		out = append(out, *d)
	}
	h.mu.RUnlock()
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out
}
