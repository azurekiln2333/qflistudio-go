package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"path/filepath"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

const (
	toolchainOperationJSONLimit       = 256 * 1024
	toolchainOperationTokenLimit      = uint64(1<<53 - 1)
	toolchainOperationReserveLifetime = 120 * time.Second
)

type toolchainOperationOutcome struct {
	ExitCode        int    `json:"exitCode"`
	Reason          string `json:"reason"`
	Stdout          string `json:"stdout"`
	Stderr          string `json:"stderr"`
	OutputTruncated bool   `json:"outputTruncated"`
}

type toolchainOperationSnapshot struct {
	Token             uint64                     `json:"token"`
	Phase             string                     `json:"phase"`
	Started           bool                       `json:"started"`
	ExecutionReturned bool                       `json:"executionReturned"`
	ResourcesReleased bool                       `json:"resourcesReleased"`
	Outcome           *toolchainOperationOutcome `json:"outcome"`
	CleanupError      string                     `json:"cleanupError"`
}

func (snapshot toolchainOperationSnapshot) clone() toolchainOperationSnapshot {
	if snapshot.Outcome != nil {
		outcome := *snapshot.Outcome
		snapshot.Outcome = &outcome
	}
	return snapshot
}

type toolchainOperationReservation struct {
	token      uint64
	reservedAt time.Time
	operation  *toolchainInProcessOperation
	cancel     context.CancelFunc
}

func (reservation *toolchainOperationReservation) snapshot() toolchainOperationSnapshot {
	snapshot := toolchainOperationSnapshot{Token: reservation.token, Phase: "reserved"}
	operation := reservation.operation
	if operation == nil {
		return snapshot
	}
	operation.mutex.Lock()
	defer operation.mutex.Unlock()
	snapshot.Started = true
	snapshot.ExecutionReturned = operation.returned
	snapshot.ResourcesReleased = operation.released
	snapshot.CleanupError = operation.cleanupError
	snapshot.Phase = "running"
	if operation.returned {
		snapshot.Phase = "returned"
		result := operation.result
		snapshot.Outcome = &toolchainOperationOutcome{
			ExitCode: result.ExitCode, Reason: result.Reason, Stdout: result.Stdout,
			Stderr: result.Stderr, OutputTruncated: result.OutputTruncated,
		}
	}
	if operation.released {
		snapshot.Phase = "released"
	}
	return snapshot
}

// One private port owns the process-wide manager and its stable host-selected
// temporary parent. Only the active token and last released proof are retained.
type toolchainOperationPort struct {
	mutex         sync.Mutex
	deps          toolchainInProcessDeps
	now           func() time.Time
	manager       *toolchainInProcessManager
	nextToken     uint64
	active        *toolchainOperationReservation
	retired       *toolchainOperationSnapshot
	retiredReason string
}

func newToolchainOperationPort(deps toolchainInProcessDeps) *toolchainOperationPort {
	return &toolchainOperationPort{deps: deps, now: time.Now}
}

func (port *toolchainOperationPort) retireLocked(snapshot toolchainOperationSnapshot, reason string) {
	if port.active.cancel != nil {
		port.active.cancel()
	}
	snapshot = snapshot.clone()
	port.retired, port.retiredReason, port.active = &snapshot, reason, nil
}

func (port *toolchainOperationPort) refreshLocked() {
	if port.active == nil {
		return
	}
	if port.active.operation == nil {
		if !port.now().Before(port.active.reservedAt.Add(toolchainOperationReserveLifetime)) {
			snapshot := port.active.snapshot()
			snapshot.Phase, snapshot.ResourcesReleased = "released", true
			port.retireLocked(snapshot, "timeout")
		}
		return
	}
	if snapshot := port.active.snapshot(); snapshot.ResourcesReleased {
		port.retireLocked(snapshot, "")
	}
}

func (port *toolchainOperationPort) lookupLocked(token uint64) (toolchainOperationSnapshot, error) {
	port.refreshLocked()
	if token != 0 && token <= toolchainOperationTokenLimit {
		if port.active != nil && port.active.token == token {
			return port.active.snapshot(), nil
		}
		if port.retired != nil && port.retired.Token == token {
			return port.retired.clone(), nil
		}
	}
	return toolchainOperationSnapshot{}, fmt.Errorf("unknown operation token")
}

func (port *toolchainOperationPort) reserve(parent string) (toolchainOperationSnapshot, error) {
	if !utf8.ValidString(parent) || strings.IndexByte(parent, 0) >= 0 ||
		!filepath.IsAbs(parent) || filepath.Clean(parent) != parent {
		return toolchainOperationSnapshot{}, fmt.Errorf("temporary parent must be clean absolute UTF-8 without NUL")
	}
	port.mutex.Lock()
	defer port.mutex.Unlock()
	port.refreshLocked()
	if port.manager == nil {
		manager, err := newToolchainInProcessManager(toolchainInProcessPolicy{
			TemporaryParent: parent, StopWait: time.Second,
		}, port.deps)
		if err != nil {
			return toolchainOperationSnapshot{}, err
		}
		port.manager = manager
	} else if port.manager.policy.TemporaryParent != parent {
		return toolchainOperationSnapshot{}, fmt.Errorf("temporary parent cannot change")
	}
	if port.active != nil {
		return toolchainOperationSnapshot{}, toolchainInProcessBusy
	}
	if port.nextToken >= toolchainOperationTokenLimit {
		return toolchainOperationSnapshot{}, fmt.Errorf("operation tokens exhausted")
	}
	port.nextToken++
	port.active = &toolchainOperationReservation{token: port.nextToken, reservedAt: port.now()}
	return port.active.snapshot(), nil
}

func (port *toolchainOperationPort) commit(token uint64, remainingMs int64, encoded []byte) (toolchainOperationSnapshot, error) {
	if remainingMs < 0 || remainingMs > 120000 {
		return toolchainOperationSnapshot{}, fmt.Errorf("remaining milliseconds must be between 0 and 120000")
	}
	request, err := decodeToolchainOperationRequest(encoded)
	if err != nil {
		return toolchainOperationSnapshot{}, err
	}
	port.mutex.Lock()
	defer port.mutex.Unlock()
	if _, err := port.lookupLocked(token); err != nil {
		return toolchainOperationSnapshot{}, err
	}
	if port.active == nil || port.active.token != token {
		if port.retiredReason == "timeout" {
			return toolchainOperationSnapshot{}, fmt.Errorf("timeout")
		}
		return toolchainOperationSnapshot{}, fmt.Errorf("operation is already released")
	}
	reservation := port.active
	if reservation.operation != nil {
		return toolchainOperationSnapshot{}, fmt.Errorf("operation is already committed")
	}
	// The caller samples its remaining budget after reserve. Preparation and
	// transport consume that same budget; commit never grants a fresh interval.
	deadline := reservation.reservedAt.Add(time.Duration(remainingMs) * time.Millisecond)
	if !port.now().Before(deadline) {
		snapshot := reservation.snapshot()
		snapshot.Phase, snapshot.ResourcesReleased = "released", true
		port.retireLocked(snapshot, "timeout")
		return toolchainOperationSnapshot{}, fmt.Errorf("timeout")
	}
	ctx, cancel := context.WithDeadline(context.Background(), deadline)
	operation, err := port.manager.start(ctx, request)
	if err != nil {
		cancel()
		if errors.Is(err, context.DeadlineExceeded) {
			snapshot := reservation.snapshot()
			snapshot.Phase, snapshot.ResourcesReleased = "released", true
			port.retireLocked(snapshot, "timeout")
			return toolchainOperationSnapshot{}, fmt.Errorf("timeout")
		}
		return toolchainOperationSnapshot{}, err
	}
	// Stop observes the operation only after this assignment under the port
	// lock. manager.start queues work but does not wait for its execution.
	reservation.operation, reservation.cancel = operation, cancel
	return reservation.snapshot(), nil
}

func (port *toolchainOperationPort) status(token uint64) (toolchainOperationSnapshot, error) {
	port.mutex.Lock()
	defer port.mutex.Unlock()
	return port.lookupLocked(token)
}

func (port *toolchainOperationPort) stop(token uint64, reason string) (toolchainOperationSnapshot, error) {
	switch reason {
	case "completed", "cancel", "dispose", "timeout", "close", "receiver_error":
	default:
		return toolchainOperationSnapshot{}, fmt.Errorf("invalid stop reason")
	}
	port.mutex.Lock()
	snapshot, err := port.lookupLocked(token)
	if err != nil {
		port.mutex.Unlock()
		return toolchainOperationSnapshot{}, err
	}
	if reason == "completed" && !snapshot.ExecutionReturned {
		port.mutex.Unlock()
		return toolchainOperationSnapshot{}, fmt.Errorf("completed requires actual execution return")
	}
	if snapshot.ResourcesReleased {
		port.mutex.Unlock()
		return snapshot, nil
	}
	reservation := port.active
	if reservation.operation == nil {
		snapshot.Phase, snapshot.ResourcesReleased = "released", true
		port.retireLocked(snapshot, reason)
		port.mutex.Unlock()
		return snapshot, nil
	}
	operation := reservation.operation
	operation.observeContext()
	// Latch the first stop before unlocking, so concurrent requests preserve
	// their accepted order. Never hold the port lock during bounded cleanup.
	operation.requestStop(reason)
	port.mutex.Unlock()
	operation.stopAndRelease(reason)
	port.mutex.Lock()
	defer port.mutex.Unlock()
	snapshot = reservation.snapshot()
	if port.active == reservation && snapshot.ResourcesReleased {
		port.retireLocked(snapshot, reason)
	}
	return snapshot, nil
}

func toolchainOperationJSON(snapshot toolchainOperationSnapshot, operationError error) string {
	if operationError != nil {
		encoded, _ := json.Marshal(struct {
			OK    bool   `json:"ok"`
			Error string `json:"error"`
		}{false, operationError.Error()})
		return string(encoded)
	}
	encoded, _ := json.Marshal(struct {
		OK bool `json:"ok"`
		toolchainOperationSnapshot
	}{true, snapshot})
	return string(encoded)
}

func decodeToolchainOperationRequest(encoded []byte) (toolchainInProcessRequest, error) {
	var request toolchainInProcessRequest
	if len(encoded) == 0 || len(encoded) > toolchainOperationJSONLimit || !utf8.Valid(encoded) || !json.Valid(encoded) {
		return request, fmt.Errorf("invalid operation request length or JSON encoding")
	}
	if err := validateToolchainOperationScalars(encoded); err != nil {
		return request, err
	}
	decoder := json.NewDecoder(bytes.NewReader(encoded))
	start, err := decoder.Token()
	if err != nil || start != json.Delim('{') {
		return request, fmt.Errorf("operation request must be an object")
	}
	fields := map[string]json.RawMessage{}
	for decoder.More() {
		key, err := decoder.Token()
		if err != nil {
			return request, err
		}
		name, ok := key.(string)
		if !ok || fields[name] != nil {
			return request, fmt.Errorf("duplicate operation request field")
		}
		switch name {
		case "projectRoot", "entryPath", "argv", "stdinPresent", "stdin":
		default:
			return request, fmt.Errorf("unknown operation request field")
		}
		var value json.RawMessage
		if err := decoder.Decode(&value); err != nil {
			return request, err
		}
		if bytes.Equal(bytes.TrimSpace(value), []byte("null")) {
			return request, fmt.Errorf("operation request fields cannot be null")
		}
		fields[name] = value
	}
	end, err := decoder.Token()
	if err != nil || end != json.Delim('}') || len(fields) != 5 {
		return request, fmt.Errorf("operation request fields are incomplete")
	}
	if _, err := decoder.Token(); err != io.EOF {
		return request, fmt.Errorf("trailing operation request data")
	}
	var stdin string
	var argv []*string
	for name, target := range map[string]any{
		"projectRoot": &request.ProjectRoot, "entryPath": &request.EntryPath,
		"argv": &argv, "stdinPresent": &request.StdinPresent, "stdin": &stdin,
	} {
		if err := json.Unmarshal(fields[name], target); err != nil {
			return request, err
		}
	}
	if len(argv) > 64 {
		return request, fmt.Errorf("argv exceeds 64 arguments")
	}
	request.Args = make([]string, len(argv))
	for index, argument := range argv {
		if argument == nil {
			return request, fmt.Errorf("argv elements must be strings")
		}
		request.Args[index] = *argument
	}
	if len(stdin) > 4096 || (!request.StdinPresent && stdin != "") {
		return request, fmt.Errorf("stdin must be at most 4096 UTF-8 bytes and match stdinPresent")
	}
	request.Stdin = []byte(stdin)
	request.Environment = []string{}
	if err := validateToolchainInput(toolchainRunOptions{Args: request.Args}); err != nil {
		return request, err
	}
	for _, path := range []string{request.ProjectRoot, request.EntryPath} {
		if !filepath.IsAbs(path) || filepath.Clean(path) != path {
			return request, fmt.Errorf("project and entry must be clean absolute paths")
		}
	}
	relative, err := filepath.Rel(request.ProjectRoot, request.EntryPath)
	if err != nil || relative == "." || relative == ".." || strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return request, fmt.Errorf("entry must be inside the project")
	}
	return request, nil
}

// encoding/json replaces lone UTF-16 surrogates. Inspect escapes before decoding
// so malformed scalar values and escaped NUL never become accepted strings.
// The caller has already checked JSON syntax and literal UTF-8.
func validateToolchainOperationScalars(encoded []byte) error {
	for index := 0; index < len(encoded); index++ {
		if encoded[index] != '"' {
			continue
		}
		for index++; index < len(encoded) && encoded[index] != '"'; index++ {
			if encoded[index] != '\\' {
				continue
			}
			index++
			if encoded[index] != 'u' {
				continue
			}
			value := toolchainOperationEscape(encoded[index+1 : index+5])
			index += 4
			if value == 0 || value >= 0xdc00 && value <= 0xdfff {
				return fmt.Errorf("operation strings require Unicode scalars without NUL")
			}
			if value >= 0xd800 && value <= 0xdbff {
				if index+6 >= len(encoded) || encoded[index+1] != '\\' || encoded[index+2] != 'u' {
					return fmt.Errorf("operation strings contain an unpaired surrogate")
				}
				low := toolchainOperationEscape(encoded[index+3 : index+7])
				if low < 0xdc00 || low > 0xdfff {
					return fmt.Errorf("operation strings contain an unpaired surrogate")
				}
				index += 6
			}
		}
	}
	return nil
}

func toolchainOperationEscape(digits []byte) uint16 {
	var value uint16
	for _, digit := range digits {
		value <<= 4
		switch {
		case digit >= '0' && digit <= '9':
			value += uint16(digit - '0')
		case digit >= 'a' && digit <= 'f':
			value += uint16(digit-'a') + 10
		case digit >= 'A' && digit <= 'F':
			value += uint16(digit-'A') + 10
		}
	}
	return value
}
