package main

import (
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
)

func workerConfigJSON(t *testing.T, config toolchainWorkerConfig) []byte {
	t.Helper()
	encoded, err := json.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	return encoded
}

func TestToolchainWorkerConfigRejectsOpenOrAmbiguousFields(t *testing.T) {
	root := toolchainTestDirectory(t)
	config := toolchainWorkerConfig{ProjectRoot: root, EntryPath: filepath.Join(root, "main.go"), TemporaryDirectory: root, Argv: []string{}, ProjectFD: 3, EntryFD: 4, TemporaryFD: 5}
	valid := string(workerConfigJSON(t, config))
	if _, err := decodeToolchainWorkerConfig([]byte(valid)); err != nil {
		t.Fatalf("valid private config rejected: %v", err)
	}
	for _, encoded := range []string{
		"null", "[]", "{}", valid + "{}", valid[:len(valid)-1] + `,"unknown":1}`,
		valid[:len(valid)-1] + `,"projectFd":3}`, strings.Replace(valid, `"argv":[]`, `"argv":null`, 1),
		strings.Replace(valid, `"projectFd":3`, `"projectFd":3.0`, 1),
		strings.Replace(valid, `"projectFd":3`, `"projectFd":0`, 1),
		strings.Replace(valid, `"projectFd":3,`, "", 1), string([]byte{0xff}),
		strings.Repeat(" ", 65537),
	} {
		if _, err := decodeToolchainWorkerConfig([]byte(encoded)); err == nil {
			t.Fatalf("invalid config accepted: %q", encoded)
		}
	}
	config.EntryPath = filepath.Join(filepath.Dir(root), "outside.go")
	if _, err := decodeToolchainWorkerConfig(workerConfigJSON(t, config)); err == nil {
		t.Fatal("outside selected entry accepted")
	}
}

func TestToolchainWorkerConfigFailuresReturnNoProgramOutput(t *testing.T) {
	if response := toolchainWorkerJSON([]byte(`{"unknown":1}`)); response != `{"exitCode":2,"kind":"invalid_config"}` {
		t.Fatalf("unexpected rejection receipt: %s", response)
	}
}
