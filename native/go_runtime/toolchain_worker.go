package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"path/filepath"
	"strings"
	"unicode/utf8"
)

// This is an internal parent-to-worker message, not a qfli-toolchain request.
// The parent forks before loading Go and passes retained parser descriptors.
type toolchainWorkerConfig struct {
	ProjectRoot        string   `json:"projectRoot"`
	EntryPath          string   `json:"entryPath"`
	TemporaryDirectory string   `json:"temporaryDirectory"`
	Argv               []string `json:"argv"`
	ProjectFD          int      `json:"projectFd"`
	EntryFD            int      `json:"entryFd"`
	TemporaryFD        int      `json:"temporaryFd"`
}

type toolchainWorkerResult struct {
	ExitCode int    `json:"exitCode"`
	Kind     string `json:"kind"`
}

func decodeToolchainWorkerConfig(encoded []byte) (toolchainWorkerConfig, error) {
	var config toolchainWorkerConfig
	if len(encoded) == 0 || len(encoded) > 65536 || !utf8.Valid(encoded) {
		return config, fmt.Errorf("invalid worker config length or encoding")
	}
	decoder := json.NewDecoder(bytes.NewReader(encoded))
	start, err := decoder.Token()
	if err != nil || start != json.Delim('{') {
		return config, fmt.Errorf("worker config must be an object")
	}
	fields := map[string]json.RawMessage{}
	allowed := map[string]bool{"projectRoot": true, "entryPath": true, "temporaryDirectory": true, "argv": true, "projectFd": true, "entryFd": true, "temporaryFd": true}
	for decoder.More() {
		key, err := decoder.Token()
		if err != nil {
			return config, err
		}
		name, ok := key.(string)
		if !ok || !allowed[name] || fields[name] != nil {
			return config, fmt.Errorf("unknown or duplicate worker config field")
		}
		var value json.RawMessage
		if err := decoder.Decode(&value); err != nil {
			return config, err
		}
		if bytes.Equal(value, []byte("null")) {
			return config, fmt.Errorf("worker config fields cannot be null")
		}
		fields[name] = value
	}
	end, err := decoder.Token()
	if err != nil || end != json.Delim('}') || len(fields) != len(allowed) {
		return config, fmt.Errorf("worker config fields are incomplete")
	}
	if _, err := decoder.Token(); err != io.EOF {
		return config, fmt.Errorf("trailing worker config data")
	}
	if err := json.Unmarshal(encoded, &config); err != nil {
		return config, err
	}
	for _, name := range []string{config.ProjectRoot, config.EntryPath, config.TemporaryDirectory} {
		if !filepath.IsAbs(name) || filepath.Clean(name) != name || strings.ContainsRune(name, 0) {
			return config, fmt.Errorf("worker paths must be clean absolute labels")
		}
	}
	relative, err := filepath.Rel(config.ProjectRoot, config.EntryPath)
	if err != nil || relative == "." || relative == ".." || strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return config, fmt.Errorf("worker entry is outside the project")
	}
	if config.ProjectFD < 3 || config.EntryFD < 3 || config.TemporaryFD < 3 {
		return config, fmt.Errorf("worker source descriptors must exclude standard IO")
	}
	if err := validateToolchainInput(toolchainRunOptions{Args: config.Argv}); err != nil {
		return config, err
	}
	return config, nil
}

func toolchainWorkerJSON(encoded []byte) (result string) {
	defer func() {
		if recover() != nil {
			result = `{"exitCode":1,"kind":"evaluation_error"}`
		}
	}()
	config, err := decodeToolchainWorkerConfig(encoded)
	if err != nil {
		return `{"exitCode":2,"kind":"invalid_config"}`
	}
	response := runToolchainWorker(config)
	payload, err := json.Marshal(response)
	if err != nil {
		return `{"exitCode":1,"kind":"evaluation_error"}`
	}
	return string(payload)
}
