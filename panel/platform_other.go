//go:build !windows

package main

import (
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"runtime"
)

func platformStore(string) (CredentialStore, error) { return &MemoryStore{}, nil }
func platformError(err error)                       { fmt.Fprintln(os.Stderr, err) }
func openExternal(url string) error {
	command := "xdg-open"
	if runtime.GOOS == "darwin" {
		command = "open"
	}
	cmd := exec.Command(command, url)
	if err := cmd.Start(); err != nil {
		return err
	}
	return cmd.Process.Release()
}
func openPanel(url string) error {
	command := "xdg-open"
	if runtime.GOOS == "darwin" {
		command = "open"
	}
	if err := exec.Command(command, url).Start(); err != nil {
		return fmt.Errorf("Tarayıcı açılamadı; --headless ile başlatın")
	}
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, os.Interrupt)
	defer signal.Stop(stop)
	<-stop
	return nil
}
