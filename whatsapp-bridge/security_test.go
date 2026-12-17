package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestSecretCreatedOnceAndReused(t *testing.T) {
	p := filepath.Join(t.TempDir(), "bridge_secret.txt")
	a, err := loadOrCreateSecret(p)
	if err != nil || len(a) != 64 {
		t.Fatalf("want 64 hex chars, got %q err=%v", a, err)
	}
	b, _ := loadOrCreateSecret(p)
	if a != b {
		t.Fatal("secret must be stable across restarts")
	}
	os.WriteFile(p, []byte("short"), 0600) // too short to trust: replaced
	c, _ := loadOrCreateSecret(p)
	if len(c) != 64 || c == "short" {
		t.Fatal("weak secret must be regenerated")
	}
}

func TestRequireSecret(t *testing.T) {
	called := 0
	h := requireSecret("s3cret-s3cret-s3cret-s3cret-s3cret", func(w http.ResponseWriter, r *http.Request) { called++ })
	cases := []struct {
		header string
		want   int
	}{{"", 401}, {"wrong", 401}, {"s3cret-s3cret-s3cret-s3cret-s3cret", 200}}
	for _, c := range cases {
		req := httptest.NewRequest("POST", "/api/send", strings.NewReader("{}"))
		if c.header != "" {
			req.Header.Set(secretHeader, c.header)
		}
		rec := httptest.NewRecorder()
		h(rec, req)
		if rec.Code != c.want {
			t.Errorf("header %q: want %d got %d", c.header, c.want, rec.Code)
		}
	}
	if called != 1 {
		t.Errorf("handler must run exactly once, ran %d", called)
	}
	// an empty configured secret must never let anything through
	open := requireSecret("", func(w http.ResponseWriter, r *http.Request) { t.Error("must not run") })
	rec := httptest.NewRecorder()
	open(rec, httptest.NewRequest("POST", "/api/send", nil))
	if rec.Code != 401 {
		t.Errorf("empty secret must fail closed, got %d", rec.Code)
	}
}

func TestMediaPathPolicy(t *testing.T) {
	root := t.TempDir()
	home := filepath.Join(root, "home")
	store := filepath.Join(root, "bridge", "store")
	temp := filepath.Join(root, "tmp")
	for _, d := range []string{filepath.Join(home, "Documents"), filepath.Join(home, ".ssh"), filepath.Join(home, "AppData", "Roaming"), store, temp, filepath.Join(root, "other")} {
		os.MkdirAll(d, 0755)
	}
	touch := func(p string) string { os.WriteFile(p, []byte("x"), 0644); return p }
	ok := []string{touch(filepath.Join(home, "Documents", "a.png")), touch(filepath.Join(temp, "voice.ogg"))}
	bad := []string{
		touch(filepath.Join(home, ".ssh", "id_rsa")),
		touch(filepath.Join(home, "AppData", "Roaming", "x")),
		touch(filepath.Join(store, "whatsapp.db")),
		touch(filepath.Join(root, "other", "secret.txt")),
		filepath.Join(home, "Documents", "..", ".ssh", "id_rsa"), // traversal
	}
	for _, p := range ok {
		if err := checkMediaPath(p, home, store, temp, nil); err != nil {
			t.Errorf("should allow %s: %v", p, err)
		}
	}
	for _, p := range bad {
		if err := checkMediaPath(p, home, store, temp, nil); err == nil {
			t.Errorf("should refuse %s", p)
		}
	}
	// an explicitly configured extra folder is allowed
	extra := touch(filepath.Join(root, "other", "shared.pdf"))
	if err := checkMediaPath(extra, home, store, temp, []string{filepath.Join(root, "other")}); err != nil {
		t.Errorf("extra allowed dir should work: %v", err)
	}
	// but the store stays forbidden even inside an allowed root
	if err := checkMediaPath(filepath.Join(store, "whatsapp.db"), home, store, temp, []string{root}); err == nil {
		t.Error("store must be forbidden even under an allowed root")
	}
	// empty path means no media: fine
	if err := checkMediaPath("", home, store, temp, nil); err != nil {
		t.Error("empty path is not an error")
	}
}

func TestMediaPathSymlinkEscape(t *testing.T) {
	root := t.TempDir()
	home := filepath.Join(root, "home")
	secret := filepath.Join(root, "outside")
	os.MkdirAll(home, 0755)
	os.MkdirAll(secret, 0755)
	os.WriteFile(filepath.Join(secret, "k"), []byte("x"), 0644)
	link := filepath.Join(home, "link")
	if err := os.Symlink(secret, link); err != nil {
		// Windows without symlink privilege: a directory junction behaves the same for path resolution.
		if out, jerr := exec.Command("cmd", "/c", "mklink", "/J", link, secret).CombinedOutput(); jerr != nil {
			t.Skip("cannot create a symlink or junction here: ", err, string(out))
		}
	}
	if err := checkMediaPath(filepath.Join(link, "k"), home, filepath.Join(root, "store"), filepath.Join(root, "tmp"), nil); err == nil {
		t.Error("a symlink out of the home folder must not bypass the check")
	}
}

func TestProtectIsDefaultDeny(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("ok")) })
	mux.HandleFunc("/api/send", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("sent")) })
	mux.HandleFunc("/api/brand-new-route", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("x")) })
	h := protect("k-k-k-k-k-k-k-k-k-k-k-k-k-k-k-k-k", mux)
	get := func(path, secret string) int {
		req := httptest.NewRequest("POST", path, nil)
		if secret != "" {
			req.Header.Set(secretHeader, secret)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec.Code
	}
	if get("/api/health", "") != 200 {
		t.Error("health must stay open")
	}
	if get("/api/send", "") != 401 || get("/api/brand-new-route", "") != 401 {
		t.Error("everything except health needs the secret")
	}
	if get("/api/send", "k-k-k-k-k-k-k-k-k-k-k-k-k-k-k-k-k") != 200 {
		t.Error("correct secret must pass")
	}
}
