//go:build windows

package main

import (
	"bytes"
	"os"
	"testing"
)

func TestWindowsCredentialRoundtripIsEncryptedOnDisk(t *testing.T) {
	store, err := platformStore(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	if err := store.Save(fixtureLicense); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(store.(*windowsStore).filename)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(data, []byte(fixtureLicense)) {
		t.Fatal("credential stored as plaintext")
	}
	got, err := store.Load()
	if err != nil || got != fixtureLicense {
		t.Fatal("DPAPI credential roundtrip failed")
	}
}
