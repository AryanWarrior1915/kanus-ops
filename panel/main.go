package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"time"
)

func main() {
	if err := run(); err != nil {
		platformError(err)
		os.Exit(1)
	}
}

func run() error {
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	config, err := os.UserConfigDir()
	if err != nil {
		return err
	}
	workspace := flag.String("workspace", filepath.Join(home, "Documents", "KAN.US", "projects"), "Yeni projelerin ana klasörü")
	listen := flag.String("listen", "127.0.0.1:0", "Yalnız loopback dinleme adresi")
	headless := flag.Bool("headless", false, "Pencere açmadan yerel API sun")
	flag.Parse()
	host, _, err := net.SplitHostPort(*listen)
	if err != nil || net.ParseIP(host) == nil || !net.ParseIP(host).IsLoopback() {
		return fmt.Errorf("Yalnız loopback adresinde çalıştırılabilir")
	}
	if err := os.MkdirAll(*workspace, 0700); err != nil {
		return err
	}
	root, err := os.OpenRoot(*workspace)
	if err != nil {
		return err
	}
	defer root.Close()
	dir := filepath.Join(config, "KAN.US", "source-panel")
	profiles, err := newProfiles(filepath.Join(dir, "connections.json"))
	if err != nil {
		return err
	}
	store, err := platformStore(dir)
	if err != nil {
		return err
	}
	app := newApp(root, store, profiles)
	listener, err := net.Listen("tcp", *listen)
	if err != nil {
		return err
	}
	app.origin = "http://" + listener.Addr().String()
	server := &http.Server{Handler: app, ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 20 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 64 << 10}
	stop, interrupt := signal.NotifyContext(context.Background(), os.Interrupt)
	defer interrupt()
	go func() {
		<-stop.Done()
		app.mu.Lock()
		if app.cancel != nil {
			app.cancel()
		}
		app.mu.Unlock()
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = server.Shutdown(ctx)
	}()
	failures := make(chan error, 1)
	go func() { failures <- server.Serve(listener) }()
	if *headless {
		_ = json.NewEncoder(os.Stdout).Encode(map[string]string{"url": app.origin, "revision": "commercial-source-rebuild", "workspace": root.Name()})
		err := <-failures
		if err == http.ErrServerClosed {
			return nil
		}
		return err
	}
	if err := openPanel(app.origin); err != nil {
		interrupt()
		return fmt.Errorf("Panel penceresi açılamadı: %w", err)
	}
	interrupt()
	err = <-failures
	if err == http.ErrServerClosed || strings.Contains(fmt.Sprint(err), "closed network connection") {
		return nil
	}
	return err
}
