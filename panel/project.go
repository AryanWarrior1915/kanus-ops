package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"strings"
	"unicode"
	"unicode/utf8"
)

const maxOutput = 16 << 20

type ProjectFile struct {
	Path    string `json:"path"`
	Content string `json:"content"`
}

type Proposal struct {
	Version int           `json:"version"`
	Files   []ProjectFile `json:"files"`
}

// uniqueJSON rejects ambiguous duplicate keys at every object depth.
func uniqueJSON(data []byte) error {
	d := json.NewDecoder(bytes.NewReader(data))
	var value func() error
	value = func() error {
		t, err := d.Token()
		if err != nil {
			return err
		}
		if delimiter, ok := t.(json.Delim); ok {
			switch delimiter {
			case '{':
				seen := map[string]bool{}
				for d.More() {
					key, err := d.Token()
					if err != nil {
						return err
					}
					name, ok := key.(string)
					if !ok || seen[name] {
						return errors.New("Yinelenen JSON alanı")
					}
					seen[name] = true
					if err := value(); err != nil {
						return err
					}
				}
			case '[':
				for d.More() {
					if err := value(); err != nil {
						return err
					}
				}
			default:
				return errors.New("JSON yapısı geçersiz")
			}
			_, err = d.Token()
			return err
		}
		return nil
	}
	if err := value(); err != nil {
		return err
	}
	if _, err := d.Token(); err != io.EOF {
		return errors.New("JSON sonunda ek veri var")
	}
	return nil
}

func decodeJSON(data []byte, target any) error {
	if !utf8.Valid(data) {
		return errors.New("Geçersiz UTF-8")
	}
	if err := uniqueJSON(data); err != nil {
		return err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	return d.Decode(target)
}

func safePath(name string) bool {
	if name == "" || len(name) > 240 || !utf8.ValidString(name) || strings.IndexFunc(name, unicode.IsControl) >= 0 || name == "." || path.Clean(name) != name || strings.HasPrefix(name, "/") || strings.ContainsAny(name, "\\:\x00<>\"|?*") {
		return false
	}
	for _, segment := range strings.Split(name, "/") {
		lower := strings.ToLower(segment)
		if segment == ".." || strings.TrimRight(segment, " .") != segment {
			return false
		}
		if lower == ".git" || lower == ".ssh" || lower == ".aws" || lower == ".kanus" || strings.HasPrefix(lower, ".env") || strings.HasSuffix(lower, ".pem") || strings.HasSuffix(lower, ".key") {
			return false
		}
		base := strings.SplitN(strings.ToUpper(segment), ".", 2)[0]
		if base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" || (len(base) == 4 && (strings.HasPrefix(base, "COM") || strings.HasPrefix(base, "LPT")) && base[3] >= '1' && base[3] <= '9') {
			return false
		}
	}
	return true
}

func parseProposal(data []byte, credential string) (Proposal, error) {
	var p Proposal
	if len(data) > maxOutput {
		return p, errors.New("Proje yanıtı 16 MiB sınırını aştı")
	}
	if err := decodeJSON(data, &p); err != nil {
		return p, fmt.Errorf("Proje şeması geçersiz: %w", err)
	}
	if p.Version != 1 || len(p.Files) == 0 || len(p.Files) > 256 {
		return p, errors.New("Proje sürümü veya dosya sayısı geçersiz")
	}
	seen := map[string]bool{}
	for _, f := range p.Files {
		key := strings.ToLower(f.Path)
		if !safePath(f.Path) || seen[key] || len(f.Content) > 2<<20 || !utf8.ValidString(f.Content) || strings.ContainsRune(f.Content, 0) {
			return p, errors.New("Dosya adı, içeriği veya boyutu geçersiz")
		}
		if credential != "" && (strings.Contains(f.Content, credential) || strings.Contains(f.Path, credential)) {
			return p, errors.New("Lisans içeren yanıt uygulanamaz")
		}
		seen[key] = true
	}
	for name := range seen {
		for parent := path.Dir(name); parent != "."; parent = path.Dir(parent) {
			if seen[parent] {
				return p, errors.New("Dosya ve klasör yolları çakışıyor")
			}
		}
	}
	return p, nil
}

// A project is always new. No existing project, file, or symlink is overwritten.
func applyProject(workspace *os.Root, name string, p Proposal) error {
	if !safePath(name) || strings.Contains(name, "/") || strings.HasPrefix(name, ".") {
		return errors.New("Proje adı geçersiz")
	}
	if err := workspace.Mkdir(name, 0700); err != nil {
		return errors.New("Bu proje zaten var veya klasör oluşturulamadı; yeni bir ad seçin")
	}
	root, err := workspace.OpenRoot(name)
	if err != nil {
		return err
	}
	defer root.Close()
	var created []string
	complete := false
	defer func() {
		if !complete {
			for _, name := range created {
				_ = root.Remove(name)
			}
		}
	}()
	for _, f := range p.Files {
		if dir := path.Dir(f.Path); dir != "." {
			if err := root.MkdirAll(dir, 0700); err != nil {
				return err
			}
		}
		file, err := root.OpenFile(f.Path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			return err
		}
		created = append(created, f.Path)
		_, err = io.WriteString(file, f.Content)
		if err == nil {
			err = file.Sync()
		}
		closeErr := file.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
	}
	complete = true
	return nil
}
