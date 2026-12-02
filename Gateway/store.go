package main

import (
	"encoding/csv"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

type Store interface {
	WriteTelemetry(Telemetry) error
	Close() error
}

type CSVStore struct {
	mu sync.Mutex
	f  *os.File
	w  *csv.Writer
}

func NewCSVStore(dir string) (*CSVStore, error) {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	path := filepath.Join(dir, "telemetry.csv")
	_, statErr := os.Stat(path)
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return nil, err
	}
	w := csv.NewWriter(f)
	if os.IsNotExist(statErr) {
		w.Write([]string{"ts", "device_id", "seq", "uptime_ms", "temperature_c", "turbidity", "alert", "feeding_mode"})
		w.Flush()
	}
	return &CSVStore{f: f, w: w}, nil
}

func (c *CSVStore) WriteTelemetry(t Telemetry) error {
	temp := ""
	if t.TemperatureC != nil {
		temp = strconv.FormatFloat(*t.TemperatureC, 'f', 1, 64)
	}
	row := []string{
		t.TS.Format(time.RFC3339Nano), t.DeviceID,
		strconv.FormatUint(uint64(t.Seq), 10), strconv.FormatUint(t.UptimeMS, 10),
		temp, strconv.FormatFloat(t.TurbidityNTU, 'f', 1, 64),
		strconv.FormatBool(t.Alert), strconv.FormatBool(t.FeedingActive),
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.w.Write(row); err != nil {
		return err
	}
	c.w.Flush()
	return c.w.Error()
}

func (c *CSVStore) Close() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.w.Flush()
	return c.f.Close()
}
