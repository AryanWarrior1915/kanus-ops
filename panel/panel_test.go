package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

const fixtureLicense = "us1.fixture-not-a-real-license"

func sse(text string) string {
	data, _ := json.Marshal(map[string]any{"choices": []any{map[string]any{"index": 0, "delta": map[string]string{"content": text}, "finish_reason": nil}}})
	return "data: " + string(data) + "\n\ndata: {\"choices\":[{\"index\":0,\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n"
}

func TestIncompleteStreamsCannotProduceProject(t *testing.T) {
	for name, body := range map[string]string{
		"missing_done":        strings.Split(sse("{}"), "data: [DONE]")[0],
		"length":              strings.ReplaceAll(sse("{}"), `"stop"`, `"length"`),
		"provider_error":      "data: {\"error\":{\"code\":\"failed\"}}\n\n",
		"done_without_finish": "data: [DONE]\n\n",
		"invalid_json":        "data: {bad}\n\n",
		"invalid_utf8":        "data: {\"x\":\"\xff\"}\n\n",
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := readCompletion(strings.NewReader(body), func(string, int) {}); err == nil {
				t.Fatal("incomplete stream accepted")
			}
		})
	}
}

func TestCompletedStreamKeepsLargeUnicodeOutputAndRecoveryStatus(t *testing.T) {
	want := strings.Repeat("çok dosyalı proje\n", 3000)
	phases := []string{}
	body := ": kanus-output-recovery {\"state\":\"continuing\"}\n\n" + sse(want)
	got, err := readCompletion(strings.NewReader(body), func(phase string, n int) { phases = append(phases, phase) })
	if err != nil || string(got) != want || len(phases) < 2 || phases[0] != "Yanıt devam ettiriliyor" {
		t.Fatalf("stream recovery failed: %v", err)
	}
}

func TestUnsafeOrAmbiguousProposalsAreRejected(t *testing.T) {
	for _, name := range []string{"../outside", "/root/file", "a\\b", "file:stream", ".git/config", ".env", "NUL.txt", "con", "folder/../file", "x.", "folder//file"} {
		t.Run(name, func(t *testing.T) {
			body, _ := json.Marshal(Proposal{Version: 1, Files: []ProjectFile{{Path: name, Content: "x"}}})
			if _, err := parseProposal(body, ""); err == nil {
				t.Fatal("unsafe path accepted")
			}
		})
	}
	for _, body := range []string{`{"version":1,"version":1,"files":[]}`, `{"version":1,"files":[{"path":"x","path":"y","content":"a"}]}`, `{"version":1,"files":[{"path":"a","content":"x"},{"path":"A","content":"y"}]}`, `{"version":1,"files":[{"path":"a","content":"x"},{"path":"a/b","content":"y"}]}`} {
		if _, err := parseProposal([]byte(body), ""); err == nil {
			t.Fatal("ambiguous proposal accepted")
		}
	}
	body, _ := json.Marshal(Proposal{Version: 1, Files: []ProjectFile{{Path: "note.txt", Content: fixtureLicense}}})
	if _, err := parseProposal(body, fixtureLicense); err == nil {
		t.Fatal("license persisted to generated source")
	}
}

func TestProjectCreationNeverOverwritesExistingProject(t *testing.T) {
	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	p := Proposal{Version: 1, Files: []ProjectFile{{Path: "src/main.py", Content: "print('hello')"}, {Path: "README.md", Content: "readme"}}}
	if err := applyProject(root, "first", p); err != nil {
		t.Fatal(err)
	}
	p.Files[0].Content = "changed"
	if err := applyProject(root, "first", p); err == nil {
		t.Fatal("existing project overwritten")
	}
	got, _ := os.ReadFile(filepath.Join(dir, "first/src/main.py"))
	if string(got) != "print('hello')" {
		t.Fatal("existing source changed")
	}
}

func TestWorkspaceSymlinkDoesNotEscape(t *testing.T) {
	dir, outside := t.TempDir(), t.TempDir()
	if err := os.Symlink(outside, filepath.Join(dir, "escape")); err != nil {
		t.Skip("symlink creation unavailable on this runner")
	}
	root, _ := os.OpenRoot(dir)
	defer root.Close()
	if err := applyProject(root, "escape", Proposal{Version: 1, Files: []ProjectFile{{Path: "secret.txt", Content: "no"}}}); err == nil {
		t.Fatal("symlink project accepted")
	}
	if _, err := os.Stat(filepath.Join(outside, "secret.txt")); !os.IsNotExist(err) {
		t.Fatal("outside workspace changed")
	}
}

func fixtureApp(t *testing.T, upstream http.Handler) (*App, *httptest.Server, string) {
	t.Helper()
	provider := httptest.NewServer(upstream)
	t.Cleanup(provider.Close)
	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { root.Close() })
	profiles, _ := newProfiles("")
	app := newApp(root, &MemoryStore{}, profiles)
	app.authority = provider.URL
	server := httptest.NewServer(app)
	app.origin = server.URL
	t.Cleanup(server.Close)
	return app, server, dir
}
func post(t *testing.T, server *httptest.Server, route string, value any) (int, []byte) {
	t.Helper()
	body, _ := json.Marshal(value)
	req, _ := http.NewRequest("POST", server.URL+route, bytes.NewReader(body))
	req.Header.Set("Origin", server.URL)
	req.Header.Set("Content-Type", "application/json")
	r, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer r.Body.Close()
	data, _ := io.ReadAll(r.Body)
	return r.StatusCode, data
}
func waitTask(t *testing.T, app *App, status string) {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		app.mu.Lock()
		got := app.task.Status
		app.mu.Unlock()
		if got == status {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	app.mu.Lock()
	defer app.mu.Unlock()
	t.Fatalf("expected %s, task=%+v", status, app.task)
}

func TestPanelLicenseAttachmentsReviewAndApply(t *testing.T) {
	proposal := Proposal{Version: 1, Files: []ProjectFile{{Path: "calculator.py", Content: "def add(a,b): return a+b\n"}, {Path: "README.md", Content: "fixture project"}}}
	encoded, _ := json.Marshal(proposal)
	var captured []byte
	var lock sync.Mutex
	app, server, dir := fixtureApp(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+fixtureLicense {
			t.Error("license missing from authority request")
		}
		if r.URL.Path == "/v1/credits/status" {
			fmt.Fprint(w, `{"valid":true,"unlimited":false}`)
			return
		}
		lock.Lock()
		captured, _ = io.ReadAll(r.Body)
		lock.Unlock()
		w.Header().Set("Content-Type", "text/event-stream")
		w.Header().Set("X-KANUS-Output-Policy", "model-default")
		fmt.Fprint(w, sse(string(encoded)))
	}))
	if code, _ := post(t, server, "/api/license", map[string]string{"license": fixtureLicense}); code != 200 {
		t.Fatal("license not saved")
	}
	if code, body := post(t, server, "/api/task/start", map[string]any{"prompt": "Create a calculator", "project": "calculator", "attachments": []Attachment{{Name: "context.txt", Content: "use two files"}}}); code != 202 {
		t.Fatalf("task rejected: %d %s", code, body)
	}
	waitTask(t, app, "awaiting_review")
	if _, err := os.Stat(filepath.Join(dir, "calculator")); !os.IsNotExist(err) {
		t.Fatal("files applied before review")
	}
	lock.Lock()
	var sent map[string]json.RawMessage
	if json.Unmarshal(captured, &sent) != nil {
		t.Fatal("invalid provider request")
	}
	if _, ok := sent["max_tokens"]; ok {
		t.Fatal("client imposed output token cap")
	}
	if bytes.Contains(captured, []byte(fixtureLicense)) || !bytes.Contains(captured, []byte("context.txt")) {
		t.Fatal("license leaked or attachment missing")
	}
	lock.Unlock()
	if code, body := post(t, server, "/api/task/apply", map[string]uint64{"task_id": 1}); code != 200 {
		t.Fatalf("apply rejected %s", body)
	}
	data, err := os.ReadFile(filepath.Join(dir, "calculator/calculator.py"))
	if err != nil || string(data) != proposal.Files[0].Content {
		t.Fatal("project file mismatch")
	}
	response, err := server.Client().Get(server.URL + "/api/state")
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	state, _ := io.ReadAll(response.Body)
	if bytes.Contains(state, []byte(fixtureLicense)) {
		t.Fatal("license returned in public state")
	}
}

func TestHostAndOriginCannotBeBypassed(t *testing.T) {
	_, server, _ := fixtureApp(t, http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("unexpected authority request") }))
	for _, test := range []struct{ method, origin, host string }{{"POST", "", ""}, {"POST", "https://attacker.example", ""}, {"GET", "", "attacker.example"}} {
		req, _ := http.NewRequest(test.method, server.URL+"/api/license", strings.NewReader(`{"license":"x"}`))
		if test.origin != "" {
			req.Header.Set("Origin", test.origin)
		}
		if test.host != "" {
			req.Host = test.host
		}
		r, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		r.Body.Close()
		if r.StatusCode != 403 {
			t.Fatal("cross-origin or rebound host accepted")
		}
	}
}

func TestTruncatedModelNeverAppliesFiles(t *testing.T) {
	app, server, dir := fixtureApp(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/credits/status" {
			fmt.Fprint(w, `{"valid":true}`)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		w.Header().Set("X-KANUS-Output-Policy", "model-default")
		fmt.Fprint(w, strings.Split(sse(`{"version":1,"files":[]}`), "data: [DONE]")[0])
	}))
	post(t, server, "/api/license", map[string]string{"license": fixtureLicense})
	post(t, server, "/api/task/start", map[string]any{"prompt": "x", "project": "failed", "attachments": []Attachment{}})
	waitTask(t, app, "failed")
	if _, err := os.Stat(filepath.Join(dir, "failed")); !os.IsNotExist(err) {
		t.Fatal("incomplete stream wrote files")
	}
	if code, _ := post(t, server, "/api/task/apply", map[string]uint64{"task_id": 1}); code != 409 {
		t.Fatal("incomplete proposal applied")
	}
}

func TestCancelStopsTheModelConnection(t *testing.T) {
	started := make(chan struct{})
	app, server, _ := fixtureApp(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/credits/status" {
			fmt.Fprint(w, `{"valid":true}`)
			return
		}
		io.Copy(io.Discard, r.Body)
		close(started)
		<-r.Context().Done()
	}))
	post(t, server, "/api/license", map[string]string{"license": fixtureLicense})
	post(t, server, "/api/task/start", map[string]any{"prompt": "x", "project": "canceled", "attachments": []Attachment{}})
	select {
	case <-started:
	case <-time.After(time.Second):
		t.Fatal("upstream not started")
	}
	post(t, server, "/api/task/cancel", map[string]any{})
	waitTask(t, app, "canceled")
}

func TestConnectionsDoNotPersistOrReturnSessionKeys(t *testing.T) {
	filename := filepath.Join(t.TempDir(), "connections.json")
	p, _ := newProfiles(filename)
	v := ConnectionSettings{Profiles: []Profile{{ID: "local", Name: "Local MCP", Kind: "mcp", URL: "http://127.0.0.1:9999/mcp"}}, Selected: "local", Tokens: map[string]string{"local": "fixture-session-key"}}
	if err := p.Save(v); err != nil {
		t.Fatal(err)
	}
	disk, _ := os.ReadFile(filename)
	view, _ := json.Marshal(p.View())
	if bytes.Contains(disk, []byte("fixture-session-key")) || bytes.Contains(view, []byte("fixture-session-key")) {
		t.Fatal("connection key leaked")
	}
	reloaded, err := newProfiles(filename)
	if err != nil || reloaded.tokens["local"] != "" || reloaded.View().Selected != "local" {
		t.Fatal("safe profile reload failed")
	}
}

func TestMCPHandshakeUsesSessionButNeverExecutesTools(t *testing.T) {
	var methods []string
	var methodsMu sync.Mutex
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var request struct {
			ID     int    `json:"id"`
			Method string `json:"method"`
		}
		json.NewDecoder(r.Body).Decode(&request)
		methodsMu.Lock()
		methods = append(methods, request.Method)
		methodsMu.Unlock()
		if r.Header.Get("Authorization") != "Bearer fixture-session-key" {
			t.Error("missing MCP credential")
		}
		w.Header().Set("Content-Type", "application/json")
		switch request.Method {
		case "initialize":
			w.Header().Set("Mcp-Session-Id", "fixture-session")
			fmt.Fprint(w, `{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26","serverInfo":{"name":"fixture"},"capabilities":{"tools":{}}}}`)
		case "notifications/initialized":
			if r.Header.Get("Mcp-Session-Id") != "fixture-session" {
				t.Error("missing MCP session")
			}
			w.WriteHeader(202)
		case "tools/list":
			fmt.Fprint(w, `{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"fixture-tool"}]}}`)
		default:
			t.Error("unexpected tool execution")
		}
	}))
	defer server.Close()
	p, _ := newProfiles("")
	p.Save(ConnectionSettings{Profiles: []Profile{{ID: "local", Name: "MCP", Kind: "mcp", URL: server.URL}}, Selected: "local", Tokens: map[string]string{"local": "fixture-session-key"}})
	result, err := p.Probe(context.Background(), "local")
	methodsMu.Lock()
	defer methodsMu.Unlock()
	if err != nil || result["connected"] != true || result["tools"] != 1 || len(methods) != 3 {
		t.Fatalf("MCP handshake failed: %v %+v", err, result)
	}
}

func TestMCPBlocksMetadataAndCredentialURLs(t *testing.T) {
	for _, raw := range []string{"http://169.254.169.254", "https://user:secret@example.com/mcp", "https://example.com/mcp?key=secret", "javascript:alert(1)"} {
		if _, err := profileURL(raw); err == nil {
			t.Fatal("unsafe profile URL accepted")
		}
	}
	for _, address := range []string{"169.254.169.254:80", "10.0.0.1:443", "100.100.100.200:443"} {
		ctx, cancel := context.WithTimeout(context.Background(), time.Second)
		conn, err := checkedDial(ctx, "tcp", address)
		cancel()
		if err == nil {
			conn.Close()
			t.Fatal("metadata/private address dialed")
		}
	}
}

func TestMCPRedirectNeverForwardsCredentials(t *testing.T) {
	var calls int
	var mu sync.Mutex
	destination := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { mu.Lock(); calls++; mu.Unlock() }))
	defer destination.Close()
	source := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, destination.URL, http.StatusTemporaryRedirect)
	}))
	defer source.Close()
	p, _ := newProfiles("")
	if err := p.Save(ConnectionSettings{Profiles: []Profile{{ID: "fixture", Name: "MCP", Kind: "mcp", URL: source.URL}}, Tokens: map[string]string{"fixture": "fixture-credential"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := p.Probe(context.Background(), "fixture"); err == nil {
		t.Fatal("MCP redirect followed")
	}
	mu.Lock()
	defer mu.Unlock()
	if calls != 0 {
		t.Fatal("credential sent to redirected target")
	}
}

func TestAppProfileOpensOnlyAnExplicitConfiguredApplication(t *testing.T) {
	app, server, _ := fixtureApp(t, http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("authority unexpectedly contacted") }))
	app.profiles.Save(ConnectionSettings{Profiles: []Profile{{ID: "app", Name: "Application", Kind: "app", URL: "https://example.com/app"}, {ID: "mcp", Name: "MCP", Kind: "mcp", URL: "https://example.com/mcp"}}})
	var opened string
	app.opener = func(url string) error { opened = url; return nil }
	if code, _ := post(t, server, "/api/connections/open", map[string]string{"id": "mcp"}); code != 400 || opened != "" {
		t.Fatal("non-app profile opened")
	}
	if code, _ := post(t, server, "/api/connections/open", map[string]string{"id": "app"}); code != 200 || opened != "https://example.com/app" {
		t.Fatal("configured application was not opened")
	}
}

func TestModelCapacityDenialUsesSafeReasonWithoutWritingFiles(t *testing.T) {
	app, server, dir := fixtureApp(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/credits/status" {
			fmt.Fprint(w, `{"valid":true}`)
			return
		}
		w.WriteHeader(503)
		json.NewEncoder(w).Encode(map[string]string{"reason": "provider_capacity_unavailable", "private_detail": fixtureLicense})
	}))
	post(t, server, "/api/license", map[string]string{"license": fixtureLicense})
	post(t, server, "/api/task/start", map[string]any{"prompt": "x", "project": "capacity", "attachments": []Attachment{}})
	waitTask(t, app, "failed")
	app.mu.Lock()
	message := app.task.Error
	app.mu.Unlock()
	if !strings.Contains(message, "GPU kapasitesi") || strings.Contains(message, fixtureLicense) {
		t.Fatal("unsafe or missing capacity reason")
	}
	if _, err := os.Stat(filepath.Join(dir, "capacity")); !os.IsNotExist(err) {
		t.Fatal("denied request created project")
	}
}
