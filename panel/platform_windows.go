//go:build windows

package main

import (
	"errors"
	"os"
	"path/filepath"
	"runtime"
	"unsafe"

	webview "github.com/jchv/go-webview2"
	"golang.org/x/sys/windows"
)

type windowsStore struct{ filename string }

func platformError(err error) {
	body, _ := windows.UTF16PtrFromString(err.Error())
	title, _ := windows.UTF16PtrFromString("KAN.US")
	windows.NewLazySystemDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(body)), uintptr(unsafe.Pointer(title)), 0x10)
}
func openExternal(url string) error {
	verb, _ := windows.UTF16PtrFromString("open")
	target, err := windows.UTF16PtrFromString(url)
	if err != nil {
		return err
	}
	return windows.ShellExecute(0, verb, target, nil, nil, 1)
}

func platformStore(dir string) (CredentialStore, error) {
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, err
	}
	return &windowsStore{filepath.Join(dir, "license.dpapi")}, nil
}
func (*windowsStore) Kind() string { return "windows-dpapi" }
func protect(data []byte, encrypt bool) ([]byte, error) {
	if len(data) == 0 || len(data) > 65536 {
		return nil, errors.New("Güvenli veri boyutu geçersiz")
	}
	in := windows.DataBlob{Size: uint32(len(data)), Data: &data[0]}
	var out windows.DataBlob
	var err error
	if encrypt {
		err = windows.CryptProtectData(&in, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &out)
	} else {
		err = windows.CryptUnprotectData(&in, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &out)
	}
	runtime.KeepAlive(data)
	if err != nil {
		return nil, err
	}
	defer windows.LocalFree(windows.Handle(uintptr(unsafe.Pointer(out.Data))))
	return append([]byte(nil), unsafe.Slice(out.Data, int(out.Size))...), nil
}
func (s *windowsStore) Load() (string, error) {
	b, err := os.ReadFile(s.filename)
	if errors.Is(err, os.ErrNotExist) {
		return "", nil
	}
	if err != nil {
		return "", err
	}
	data, err := protect(b, false)
	if err != nil || len(data) > 4096 {
		return "", errors.New("Kayıtlı Windows lisansı açılamadı")
	}
	return string(data), nil
}
func (s *windowsStore) Save(key string) error {
	if key == "" {
		err := os.Remove(s.filename)
		if errors.Is(err, os.ErrNotExist) {
			return nil
		}
		return err
	}
	if len(key) > 4096 {
		return errors.New("Lisans boyutu geçersiz")
	}
	b, err := protect([]byte(key), true)
	if err != nil {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(s.filename), ".license-*")
	if err != nil {
		return err
	}
	name := f.Name()
	defer os.Remove(name)
	_, err = f.Write(b)
	if err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(name, s.filename)
}
func openPanel(url string) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	config, err := os.UserConfigDir()
	if err != nil {
		return err
	}
	w := webview.NewWithOptions(webview.WebViewOptions{AutoFocus: true, DataPath: filepath.Join(config, "KAN.US", "source-panel", "webview"), WindowOptions: webview.WindowOptions{Title: "KAN.US — Proje paneli", Width: 1280, Height: 900, Center: true}})
	if w == nil {
		return errors.New("Microsoft Edge WebView2 Runtime gerekli")
	}
	defer w.Destroy()
	w.Navigate(url)
	w.Run()
	return nil
}
