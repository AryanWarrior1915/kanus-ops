package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Runs only under browser_smoke.cjs. All authorities and MCP endpoints are local fixtures.
func TestBrowserFixture(t *testing.T) {
	filename := os.Getenv("KANUS_BROWSER_FIXTURE")
	if filename == "" {
		t.Skip("explicit browser fixture harness only")
	}
	proposal, _ := json.Marshal(Proposal{Version: 1, Files: []ProjectFile{{Path: "calculator.py", Content: "def add(a, b):\n    return a + b\n"}, {Path: "README.md", Content: "KANUS_BROWSER_PROJECT_OK"}}})
	app, server, dir := fixtureApp(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/credits/status" {
			fmt.Fprint(w, `{"valid":true}`)
			return
		}
		body, _ := io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "text/event-stream")
		w.Header().Set("X-KANUS-Output-Policy", "model-default")
		wire := sse(string(proposal))
		if strings.Contains(string(body), "simulate-truncation") {
			wire = strings.Split(wire, "data: [DONE]")[0]
		}
		fmt.Fprint(w, wire)
	}))
	mcp := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var v struct {
			ID     int    `json:"id"`
			Method string `json:"method"`
		}
		json.NewDecoder(r.Body).Decode(&v)
		w.Header().Set("Content-Type", "application/json")
		switch v.Method {
		case "initialize":
			fmt.Fprint(w, `{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26","serverInfo":{"name":"Browser fixture MCP"},"capabilities":{}}}`)
		case "notifications/initialized":
			w.WriteHeader(202)
		default:
			t.Error("unexpected MCP operation")
		}
	}))
	defer mcp.Close()
	settings := filepath.Join(t.TempDir(), "connections.json")
	app.profiles, _ = newProfiles(settings)
	opened := filepath.Join(t.TempDir(), "opened.txt")
	app.opener = func(url string) error { return os.WriteFile(opened, []byte(url), 0600) }
	data, _ := json.Marshal(map[string]string{"url": server.URL, "mcp": mcp.URL, "workspace": dir, "settings_file": settings, "opened_file": opened})
	if err := os.WriteFile(filename, data, 0600); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(60 * time.Second)
	for time.Now().Before(deadline) {
		if _, err := os.Stat(filename + ".done"); err == nil {
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("browser harness did not finish")
}
