package main

// Bridge hardening (Happy AI 2.0, Phase 1).
//
//   * The send and download routes require a shared secret in the X-Bridge-Secret header. The secret lives in
//     store/bridge_secret.txt and is read by the MCP server. The Happy AI agent is never given it, so the agent
//     process cannot send WhatsApp messages (this is what makes Shadow Mode structural, not just a setting).
//   * /api/health stays open so the agent and scripts can check that the bridge is up.
//   * Files sent through media_path must come from the user's own folders, never from credential stores or from
//     the bridge's own store (which holds the WhatsApp session keys).

import (
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

const secretHeader = "X-Bridge-Secret"

// loadOrCreateSecret returns the shared secret, creating a random 256-bit one on first start.
func loadOrCreateSecret(path string) (string, error) {
	if b, err := os.ReadFile(path); err == nil {
		s := strings.TrimSpace(string(b))
		if len(s) >= 32 {
			return s, nil
		}
	}
	buf := make([]byte, 32)
	if _, err := rand.Read(buf); err != nil {
		return "", fmt.Errorf("cannot generate secret: %v", err)
	}
	s := hex.EncodeToString(buf)
	if err := os.WriteFile(path, []byte(s+"\n"), 0600); err != nil {
		return "", fmt.Errorf("cannot write secret file: %v", err)
	}
	return s, nil
}

// requireSecret wraps a handler so it only runs when the correct secret header is present.
func requireSecret(secret string, next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		got := r.Header.Get(secretHeader)
		if secret == "" || subtle.ConstantTimeCompare([]byte(got), []byte(secret)) != 1 {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		next(w, r)
	}
}

// sensitiveHomeDirs are never allowed as a media source even though they live under the user's profile.
var sensitiveHomeDirs = []string{".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".claude", ".config", "AppData"}

func samePathPrefix(path, dir string) bool {
	if runtime.GOOS == "windows" {
		path, dir = strings.ToLower(path), strings.ToLower(dir)
	}
	if path == dir {
		return true
	}
	return strings.HasPrefix(path, dir+string(os.PathSeparator))
}

func resolve(p string) (string, error) {
	abs, err := filepath.Abs(p)
	if err != nil {
		return "", err
	}
	if real, err := filepath.EvalSymlinks(abs); err == nil { // resolves symlinks and 8.3 short names
		return real, nil
	}
	return abs, nil
}

// checkMediaPath decides whether a local file may be sent. extraAllowed are extra root folders (from
// HAPPYAI_MEDIA_DIRS, separated by the OS path-list separator).
func checkMediaPath(p, home, storeDir, tempDir string, extraAllowed []string) error {
	if p == "" {
		return nil
	}
	file, err := resolve(p)
	if err != nil {
		return fmt.Errorf("invalid media path")
	}
	if store, err := resolve(storeDir); err == nil && samePathPrefix(file, store) {
		return fmt.Errorf("media path is not allowed")
	}
	allowedRoots := []string{}
	if t, err := resolve(tempDir); err == nil {
		allowedRoots = append(allowedRoots, t)
	}
	for _, e := range extraAllowed {
		if e = strings.TrimSpace(e); e != "" {
			if r, err := resolve(e); err == nil {
				allowedRoots = append(allowedRoots, r)
			}
		}
	}
	for _, root := range allowedRoots {
		if samePathPrefix(file, root) {
			return nil
		}
	}
	h, err := resolve(home)
	if err != nil || !samePathPrefix(file, h) {
		return fmt.Errorf("media path is outside the allowed folders")
	}
	for _, d := range sensitiveHomeDirs {
		if samePathPrefix(file, filepath.Join(h, d)) {
			return fmt.Errorf("media path is not allowed")
		}
	}
	return nil
}

func mediaAllowedExtra() []string {
	v := os.Getenv("HAPPYAI_MEDIA_DIRS")
	if v == "" {
		return nil
	}
	return strings.Split(v, string(os.PathListSeparator))
}

// bridgeSecret is set once in main() before the REST server starts.
var bridgeSecret string

// protect is default-deny: every route except the health check needs the secret, including routes added later.
func protect(secret string, next http.Handler) http.Handler {
	guarded := requireSecret(secret, next.ServeHTTP)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/health" {
			next.ServeHTTP(w, r)
			return
		}
		guarded(w, r)
	})
}

func userHome() string {
	if h, err := os.UserHomeDir(); err == nil {
		return h
	}
	return ""
}
