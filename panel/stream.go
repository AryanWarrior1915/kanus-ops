package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"io"
	"strings"
	"unicode/utf8"
)

// No files are eligible for application until both stop and [DONE] are observed.
func readCompletion(reader io.Reader, progress func(string, int)) ([]byte, error) {
	scanner := bufio.NewScanner(reader)
	scanner.Buffer(make([]byte, 4096), 1<<20)
	var output strings.Builder
	var event []string
	finish, done := "", false
	wire := 0
	consume := func() error {
		if len(event) == 0 {
			return nil
		}
		data := strings.Join(event, "\n")
		event = nil
		if data == "[DONE]" {
			if finish != "stop" {
				return errors.New("Model akışı tamamlanmadı; başarılı bitiş doğrulanmadı")
			}
			done = true
			return nil
		}
		var frame struct {
			Error   json.RawMessage `json:"error"`
			Choices []struct {
				Index int `json:"index"`
				Delta struct {
					Content *string `json:"content"`
				} `json:"delta"`
				Finish *string `json:"finish_reason"`
			} `json:"choices"`
		}
		if err := json.Unmarshal([]byte(data), &frame); err != nil {
			return errors.New("Model akış biçimi geçersiz")
		}
		if len(frame.Error) > 0 && string(frame.Error) != "null" {
			return errors.New("Model sunucusu isteği tamamlayamadı; dosyalar uygulanmadı")
		}
		if len(frame.Choices) > 1 {
			return errors.New("Birden fazla model seçeneği kabul edilmedi")
		}
		for _, choice := range frame.Choices {
			if choice.Index != 0 {
				return errors.New("Model seçenek sırası geçersiz")
			}
			if choice.Delta.Content != nil && *choice.Delta.Content != "" {
				if finish != "" {
					return errors.New("Model bitişinden sonra içerik geldi")
				}
				if output.Len()+len(*choice.Delta.Content) > maxOutput {
					return errors.New("Model yanıtı 16 MiB sınırını aştı")
				}
				output.WriteString(*choice.Delta.Content)
				progress("Yanıt üretiliyor", output.Len())
			}
			if choice.Finish != nil {
				if finish != "" {
					return errors.New("Tekrarlanan model bitişi")
				}
				finish = *choice.Finish
				if finish != "stop" {
					return errors.New("Model yanıtı tamamlanmadı; çıktı devamı veya sağlayıcı sınırı nedeniyle kesildi")
				}
			}
		}
		return nil
	}
	for scanner.Scan() {
		line := scanner.Text()
		wire += len(line)
		if !utf8.ValidString(line) {
			return nil, errors.New("Model akışı geçerli UTF-8 değil")
		}
		if wire > 64<<20 {
			return nil, errors.New("Model aktarım sınırı aşıldı")
		}
		if line == "" {
			if err := consume(); err != nil {
				return nil, err
			}
			if done {
				break
			}
			continue
		}
		if strings.HasPrefix(line, ": kanus-output-recovery ") {
			var state struct {
				State string `json:"state"`
			}
			if json.Unmarshal([]byte(strings.TrimPrefix(line, ": kanus-output-recovery ")), &state) == nil && state.State == "continuing" {
				progress("Yanıt devam ettiriliyor", output.Len())
			}
		}
		if strings.HasPrefix(line, "data:") {
			event = append(event, strings.TrimPrefix(strings.TrimPrefix(line, "data:"), " "))
		}
	}
	if err := scanner.Err(); err != nil {
		return nil, errors.New("Model bağlantısı kesildi; dosyalar uygulanmadı")
	}
	if !done || finish != "stop" || output.Len() == 0 {
		return nil, errors.New("Model akışı tamamlanmadı; dosyalar uygulanmadı")
	}
	return []byte(output.String()), nil
}
