package imageapi

import (
	"encoding/json"
	"net/http"
	"testing"
)

func TestAdmissionDenialsDoNotCreateWork(t *testing.T) {
	cases := []struct {
		name, state, reason string
		dailyLeft           int
		maxUptimeOK         bool
	}{
		{"warm_zero_budget", "IMAGE_READY", "daily_runtime", 0, true},
		{"warm_negative_budget", "IMAGE_READY", "daily_runtime", -1, true},
		{"warm_uptime_denied", "IMAGE_READY", "max_uptime", 3600, false},
		{"cold_zero_budget", "COLD", "daily_runtime", 0, true},
		{"cold_negative_budget", "COLD", "daily_runtime", -1, true},
		{"swap_zero_budget", "CHAT_READY", "daily_runtime", 0, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			generated, boots := 0, 0
			s := New(Options{
				Directory: subDir(),
				Rates:     map[RateKey]int{{"klein", "1024x1024"}: 2}, // fixture only
				Snapshot: EngineSnapshot{
					State: tc.state, SlotReady: true,
					ModelStaged:  map[string]bool{"klein": true},
					DailyLeftSec: tc.dailyLeft, MaxUptimeOK: tc.maxUptimeOK,
				},
				AcceptColdSwap: true,
				OnBootIntent:   func(string) { boots++ },
				Generator: func(model, prompt, size string, seed uint32) (string, []byte, error) {
					generated++
					return fixtureGen(model, prompt, size, seed)
				},
			})
			rec := doPOST(t, s, `{"prompt":"admission regression"}`, authIdem())
			var response struct {
				Error   apiError                   `json:"error"`
				Credits map[string]json.RawMessage `json:"credits"`
			}
			if err := json.Unmarshal(rec.Body.Bytes(), &response); err != nil {
				t.Fatal(err)
			}
			if rec.Code != http.StatusServiceUnavailable || response.Error.Code != "not_ready" || response.Error.Reason != tc.reason {
				t.Fatalf("expected admission denial %q, got HTTP %d: %s", tc.reason, rec.Code, rec.Body)
			}
			if generated != 0 || boots != 0 || len(s.jobs) != 0 || len(s.byIdem) != 0 || len(s.outputs) != 0 || len(s.activeLic) != 0 {
				t.Fatal("denied request generated an image, requested boot, or retained work")
			}
			for _, name := range []string{"reserved", "committed", "released"} {
				var value int
				raw, ok := response.Credits[name]
				if !ok || json.Unmarshal(raw, &value) != nil || value != 0 {
					t.Fatalf("denied request must report zero %s credits: %v", name, response.Credits)
				}
			}
		})
	}
}
