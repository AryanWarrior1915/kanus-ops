package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

type Profile struct {
	ID   string `json:"id"`
	Name string `json:"name"`
	Kind string `json:"kind"`
	URL  string `json:"url"`
}
type ConnectionSettings struct {
	Profiles []Profile         `json:"profiles"`
	Selected string            `json:"selected"`
	Tokens   map[string]string `json:"tokens,omitempty"` // session-only; never persisted or returned
}
type Profiles struct {
	mu       sync.Mutex
	settings ConnectionSettings
	tokens   map[string]string
	filename string
}

func (p *Profiles) Application(id string) (string, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, profile := range p.settings.Profiles {
		if profile.ID == id && profile.Kind == "app" {
			if _, err := profileURL(profile.URL); err != nil {
				return "", err
			}
			return profile.URL, nil
		}
	}
	return "", errors.New("Uygulama profili bulunamadı")
}

func newProfiles(filename string) (*Profiles, error) {
	p := &Profiles{filename: filename, tokens: map[string]string{}}
	if filename != "" {
		body, err := os.ReadFile(filename)
		if err == nil {
			if len(body) > 65536 || decodeJSON(body, &p.settings) != nil || p.settings.Tokens != nil {
				return nil, errors.New("Bağlantı ayarları geçersiz")
			}
			if err := validSettings(p.settings); err != nil {
				return nil, err
			}
		} else if !errors.Is(err, os.ErrNotExist) {
			return nil, err
		}
	}
	return p, nil
}

func profileURL(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || len(raw) > 2048 || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || strings.ContainsAny(raw, "\r\n") {
		return nil, errors.New("Bağlantı URL'si geçersiz; anahtarı URL içine yazmayın")
	}
	ip := net.ParseIP(u.Hostname())
	local := strings.EqualFold(u.Hostname(), "localhost") || ip != nil && ip.IsLoopback()
	if u.Scheme != "https" && !(u.Scheme == "http" && local) {
		return nil, errors.New("HTTPS veya yalnız yerel HTTP bağlantısı gerekli")
	}
	return u, nil
}

func validSettings(v ConnectionSettings) error {
	if len(v.Profiles) > 20 {
		return errors.New("En fazla 20 bağlantı profili eklenebilir")
	}
	seen := map[string]bool{}
	for _, p := range v.Profiles {
		if !safePath(p.ID) || strings.Contains(p.ID, "/") || len(p.ID) > 64 || len(p.Name) == 0 || len(p.Name) > 128 || (p.Kind != "mcp" && p.Kind != "app") || seen[p.ID] {
			return errors.New("Bağlantı kimliği, adı veya türü geçersiz")
		}
		if _, err := profileURL(p.URL); err != nil {
			return err
		}
		seen[p.ID] = true
	}
	if v.Selected != "" && !seen[v.Selected] {
		return errors.New("Seçili bağlantı bulunamadı")
	}
	for id, token := range v.Tokens {
		if !seen[id] || len(token) > 4096 || strings.ContainsAny(token, "\r\n\t ") {
			return errors.New("Sunucu anahtarı veya profil kimliği geçersiz")
		}
	}
	return nil
}

func (p *Profiles) View() ConnectionSettings {
	p.mu.Lock()
	defer p.mu.Unlock()
	return ConnectionSettings{Profiles: append([]Profile{}, p.settings.Profiles...), Selected: p.settings.Selected}
}
func (p *Profiles) Save(v ConnectionSettings) error {
	if err := validSettings(v); err != nil {
		return err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	public := ConnectionSettings{Profiles: append([]Profile{}, v.Profiles...), Selected: v.Selected}
	if p.filename != "" {
		body, _ := json.MarshalIndent(public, "", "  ")
		if len(body) > 65536 {
			return errors.New("Bağlantı ayarları boyut sınırını aştı")
		}
		dir := filepath.Dir(p.filename)
		if err := os.MkdirAll(dir, 0700); err != nil {
			return errors.New("Ayar klasörü oluşturulamadı")
		}
		f, err := os.CreateTemp(dir, ".connections-*")
		if err != nil {
			return errors.New("Ayar dosyası açılamadı")
		}
		name := f.Name()
		defer os.Remove(name)
		_, err = f.Write(body)
		if err == nil {
			err = f.Sync()
		}
		closed := f.Close()
		if err != nil || closed != nil || os.Rename(name, p.filename) != nil {
			return errors.New("Bağlantılar kaydedilemedi")
		}
	}
	retained := map[string]string{}
	for _, profile := range v.Profiles {
		retained[profile.ID] = p.tokens[profile.ID]
	}
	for id, token := range v.Tokens {
		retained[id] = token
	}
	p.settings = public
	p.tokens = retained
	return nil
}

// Resolve once, validate every address, and dial the checked address directly.
func checkedDial(ctx context.Context, network, address string) (net.Conn, error) {
	host, port, err := net.SplitHostPort(address)
	if err != nil {
		return nil, err
	}
	local := strings.EqualFold(host, "localhost")
	if ip := net.ParseIP(host); ip != nil && ip.IsLoopback() {
		local = true
	}
	ips, err := net.DefaultResolver.LookupIPAddr(ctx, host)
	if err != nil || len(ips) == 0 {
		return nil, errors.New("MCP sunucusu çözümlenemedi")
	}
	for _, value := range ips {
		ip := value.IP
		blocked := !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.IsLoopback() || ip.IsLinkLocalUnicast()
		for _, cidr := range []string{"100.64.0.0/10", "198.18.0.0/15", "192.0.0.0/24"} {
			_, prefix, _ := net.ParseCIDR(cidr)
			blocked = blocked || prefix.Contains(ip)
		}
		if local && ip.IsLoopback() {
			blocked = false
		}
		if blocked {
			return nil, errors.New("Yerel olmayan özel ağ/metadata adresi kabul edilmedi")
		}
	}
	d := net.Dialer{Timeout: 10 * time.Second}
	return d.DialContext(ctx, network, net.JoinHostPort(ips[0].IP.String(), port))
}

func (p *Profiles) Probe(parent context.Context, id string) (map[string]any, error) {
	p.mu.Lock()
	var profile Profile
	for _, v := range p.settings.Profiles {
		if v.ID == id {
			profile = v
		}
	}
	token := p.tokens[id]
	p.mu.Unlock()
	if profile.ID == "" || profile.Kind != "mcp" {
		return nil, errors.New("HTTP MCP profili seçin")
	}
	if _, err := profileURL(profile.URL); err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(parent, 20*time.Second)
	defer cancel()
	transport := &http.Transport{DialContext: checkedDial, TLSHandshakeTimeout: 10 * time.Second, ResponseHeaderTimeout: 10 * time.Second, MaxResponseHeaderBytes: 64 << 10}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, CheckRedirect: func(*http.Request, []*http.Request) error { return errors.New("MCP yönlendirmesi kabul edilmedi") }}
	session, protocol := "", ""
	rpc := func(method string, requestID int, params any) (json.RawMessage, error) {
		payload := map[string]any{"jsonrpc": "2.0", "method": method}
		if requestID > 0 {
			payload["id"] = requestID
		}
		if params != nil {
			payload["params"] = params
		}
		body, _ := json.Marshal(payload)
		req, _ := http.NewRequestWithContext(ctx, "POST", profile.URL, bytes.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		if session != "" {
			req.Header.Set("Mcp-Session-Id", session)
		}
		if protocol != "" {
			req.Header.Set("MCP-Protocol-Version", protocol)
		}
		response, err := client.Do(req)
		if err != nil {
			return nil, errors.New("MCP bağlantısı kurulamadı")
		}
		defer response.Body.Close()
		if response.StatusCode < 200 || response.StatusCode >= 300 {
			return nil, fmt.Errorf("MCP sunucusu HTTP %d döndürdü", response.StatusCode)
		}
		if requestID == 0 {
			return nil, nil
		}
		if value := response.Header.Get("Mcp-Session-Id"); value != "" {
			if len(value) > 4096 {
				return nil, errors.New("MCP oturum başlığı geçersiz")
			}
			session = value
		}
		var data []byte
		if strings.HasPrefix(response.Header.Get("Content-Type"), "text/event-stream") {
			scanner := bufio.NewScanner(io.LimitReader(response.Body, (1<<20)+1))
			scanner.Buffer(make([]byte, 4096), 1<<20)
			var lines []string
			for scanner.Scan() {
				line := scanner.Text()
				if line == "" && len(lines) > 0 {
					data = []byte(strings.Join(lines, "\n"))
					break
				}
				if strings.HasPrefix(line, "data:") {
					lines = append(lines, strings.TrimPrefix(strings.TrimPrefix(line, "data:"), " "))
				}
			}
			if scanner.Err() != nil {
				return nil, errors.New("MCP akışı okunamadı")
			}
		} else {
			data, err = io.ReadAll(io.LimitReader(response.Body, (1<<20)+1))
			if err != nil {
				return nil, errors.New("MCP yanıtı okunamadı")
			}
		}
		var envelope struct {
			ID     int             `json:"id"`
			Result json.RawMessage `json:"result"`
			Error  json.RawMessage `json:"error"`
		}
		if len(data) > 1<<20 || json.Unmarshal(data, &envelope) != nil || envelope.ID != requestID || len(envelope.Result) == 0 || (len(envelope.Error) > 0 && string(envelope.Error) != "null") {
			return nil, errors.New("MCP JSON-RPC yanıtı geçersiz")
		}
		return envelope.Result, nil
	}
	result, err := rpc("initialize", 1, map[string]any{"protocolVersion": "2025-03-26", "capabilities": map[string]any{}, "clientInfo": map[string]string{"name": "KAN.US", "version": productVersion}})
	if err != nil {
		return nil, err
	}
	var initialized struct {
		Protocol string `json:"protocolVersion"`
		Server   struct {
			Name string `json:"name"`
		} `json:"serverInfo"`
		Capabilities map[string]json.RawMessage `json:"capabilities"`
	}
	if json.Unmarshal(result, &initialized) != nil || len(initialized.Server.Name) > 128 {
		return nil, errors.New("MCP sunucusu tanıtılamadı")
	}
	allowed := map[string]bool{"2024-11-05": true, "2025-03-26": true, "2025-06-18": true, "2025-11-25": true}
	if !allowed[initialized.Protocol] {
		return nil, errors.New("MCP protokol sürümü desteklenmiyor")
	}
	protocol = initialized.Protocol
	if _, err = rpc("notifications/initialized", 0, nil); err != nil {
		return nil, err
	}
	count := 0
	if _, ok := initialized.Capabilities["tools"]; ok {
		value, err := rpc("tools/list", 2, nil)
		if err != nil {
			return nil, err
		}
		var tools struct {
			Tools []json.RawMessage `json:"tools"`
		}
		if json.Unmarshal(value, &tools) != nil {
			return nil, errors.New("MCP araç listesi geçersiz")
		}
		count = len(tools.Tools)
	}
	return map[string]any{"connected": true, "server": initialized.Server.Name, "protocol": protocol, "tools": count, "tool_execution": false}, nil
}
