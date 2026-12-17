package main

import (
	"os"
	"testing"
	"time"
)

func TestEnqueueInboxIdempotent(t *testing.T) {
	dir := t.TempDir()
	old, _ := os.Getwd()
	defer os.Chdir(old)
	os.Chdir(dir)
	store, err := NewMessageStore()
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	for i := 0; i < 2; i++ {
		if err := store.EnqueueInbox("m1", "1@s.whatsapp.net", "1", "hi", "", time.Now(), true, 1); err != nil {
			t.Fatal(err)
		}
	}
	var n, me, cnt int
	store.db.QueryRow("SELECT COUNT(*), MAX(mentioned_me), MAX(mention_count) FROM agent_inbox").Scan(&n, &me, &cnt)
	if n != 1 || me != 1 || cnt != 1 {
		t.Fatalf("want 1 row with mention, got n=%d me=%d cnt=%d", n, me, cnt)
	}
}

func TestMentionsUser(t *testing.T) {
	if !mentionsUser([]string{"9199@s.whatsapp.net", "5555:12@lid"}, "5555", "") {
		t.Fatal("should match lid with device suffix")
	}
	if mentionsUser([]string{"1@s.whatsapp.net"}, "2", "") {
		t.Fatal("should not match")
	}
}
