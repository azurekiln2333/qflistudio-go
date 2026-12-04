package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/traefik/yaegi/interp"
)

var toolchainInProcessBusy = errors.New("in-process toolchain is busy")

type toolchainInProcessRequest struct {
	ProjectRoot  string
	EntryPath    string
	Args         []string
	StdinPresent bool
	Stdin        []byte
	Environment  []string
}

type toolchainInProcessPolicy struct {
	TemporaryParent string
	StopWait        time.Duration
}

// Dependencies are private test seams. Schedule must invoke its callback once;
// it runs off the caller's stack, before preparation. No seam changes the host
// cwd/environment or grants authority over another operation's temporary child.
type toolchainInProcessDeps struct {
	Run       func(context.Context, string, string, toolchainRunOptions) runResult
	MkdirTemp func(string, string) (string, error)
	RemoveAll func(string) error
	Configure func(*interp.Interpreter) error
	Schedule  func(func())
}

type toolchainInProcessOutcome struct {
	ExitCode        int
	Reason          string
	Stdout          string
	Stderr          string
	OutputTruncated bool
}

type toolchainInProcessStopOutcome struct {
	ExecutionReturned      bool
	OwnedResourcesReleased bool
	CleanupError           string
}

type toolchainInProcessManager struct {
	mutex  sync.Mutex
	policy toolchainInProcessPolicy
	deps   toolchainInProcessDeps
	active *toolchainInProcessOperation
}

// This operation owns one evaluator epoch and one random temporary child. It
// does not prove release of arbitrary resources retained by compiled libraries.
type toolchainInProcessOperation struct {
	manager  *toolchainInProcessManager
	parent   context.Context
	context  context.Context
	deadline time.Time
	cancel   context.CancelFunc
	request  toolchainInProcessRequest
	capture  toolchainInProcessCapture

	mutex          sync.Mutex
	changed        chan struct{}
	executionDone  chan struct{}
	returned       bool
	released       bool
	stopReason     string
	programExit    bool
	temporary      string
	cleanupRunning bool
	cleanupError   string
	result         toolchainInProcessOutcome
}

func newToolchainInProcessManager(policy toolchainInProcessPolicy, deps toolchainInProcessDeps) (*toolchainInProcessManager, error) {
	if !filepath.IsAbs(policy.TemporaryParent) || filepath.Clean(policy.TemporaryParent) != policy.TemporaryParent {
		return nil, fmt.Errorf("temporary parent must be clean and absolute")
	}
	if policy.StopWait <= 0 {
		return nil, fmt.Errorf("stop wait must be positive")
	}
	if deps.Run == nil {
		deps.Run = runGoToolchain
	}
	if deps.MkdirTemp == nil {
		deps.MkdirTemp = os.MkdirTemp
	}
	if deps.RemoveAll == nil {
		deps.RemoveAll = os.RemoveAll
	}
	if deps.Schedule == nil {
		deps.Schedule = func(run func()) { run() }
	}
	return &toolchainInProcessManager{policy: policy, deps: deps}, nil
}

func (manager *toolchainInProcessManager) start(ctx context.Context, request toolchainInProcessRequest) (*toolchainInProcessOperation, error) {
	if ctx == nil {
		return nil, fmt.Errorf("execution context is required")
	}
	deadline, hasDeadline := ctx.Deadline()
	if !hasDeadline {
		return nil, fmt.Errorf("execution requires an absolute deadline")
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if !time.Now().Before(deadline) {
		return nil, context.DeadlineExceeded
	}
	if !filepath.IsAbs(request.ProjectRoot) || filepath.Clean(request.ProjectRoot) != request.ProjectRoot ||
		!filepath.IsAbs(request.EntryPath) || filepath.Clean(request.EntryPath) != request.EntryPath {
		return nil, fmt.Errorf("project and entry must be clean absolute paths")
	}
	relative, err := filepath.Rel(request.ProjectRoot, request.EntryPath)
	if err != nil || relative == "." || relative == ".." || strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return nil, fmt.Errorf("entry must be inside the project")
	}
	if (!request.StdinPresent && len(request.Stdin) != 0) || len(request.Stdin) > 4096 ||
		!utf8.Valid(request.Stdin) || strings.IndexByte(string(request.Stdin), 0) >= 0 {
		return nil, fmt.Errorf("stdin must be at most 4096 UTF-8 bytes without NUL and match stdinPresent")
	}
	if err := validateToolchainInput(toolchainRunOptions{Args: request.Args}); err != nil {
		return nil, err
	}
	// Snapshot all mutable caller-owned input before scheduling any work.
	request.Args = append([]string(nil), request.Args...)
	request.Stdin = append([]byte(nil), request.Stdin...)
	request.Environment = append([]string(nil), request.Environment...)
	manager.mutex.Lock()
	defer manager.mutex.Unlock()
	if manager.active != nil {
		return nil, toolchainInProcessBusy
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if !time.Now().Before(deadline) {
		return nil, context.DeadlineExceeded
	}
	execution, cancel := context.WithCancel(ctx)
	operation := &toolchainInProcessOperation{
		manager: manager, parent: ctx, context: execution, deadline: deadline, cancel: cancel, request: request,
		changed: make(chan struct{}), executionDone: make(chan struct{}),
	}
	manager.active = operation
	go operation.watchContext()
	go func() { manager.deps.Schedule(operation.execute) }()
	return operation, nil
}

func (operation *toolchainInProcessOperation) completion() <-chan struct{} {
	return operation.executionDone
}

// The value is immutable once execution returns, even if cleanup must be retried.
func (operation *toolchainInProcessOperation) outcome() (toolchainInProcessOutcome, bool) {
	operation.mutex.Lock()
	defer operation.mutex.Unlock()
	return operation.result, operation.returned
}

func (operation *toolchainInProcessOperation) notifyLocked() {
	close(operation.changed)
	operation.changed = make(chan struct{})
}

func (operation *toolchainInProcessOperation) watchContext() {
	timer := time.NewTimer(time.Until(operation.deadline))
	defer timer.Stop()
	select {
	case <-operation.parent.Done():
		operation.observeContext()
	case <-timer.C:
		operation.observeContext()
	case <-operation.executionDone:
	}
}

func (operation *toolchainInProcessOperation) observeContext() {
	if err := operation.parent.Err(); err != nil {
		reason := "cancelled"
		if errors.Is(err, context.DeadlineExceeded) {
			reason = "timeout"
		}
		operation.requestStop(reason)
	} else if !time.Now().Before(operation.deadline) {
		operation.requestStop("timeout")
	}
}

func (operation *toolchainInProcessOperation) requestStop(reason string) {
	switch reason {
	case "cancel", "dispose":
		reason = "cancelled"
	case "timeout", "cancelled", "receiver_error", "close":
	default:
		return
	}
	operation.mutex.Lock()
	if !operation.returned && operation.stopReason == "" {
		operation.stopReason = reason
		operation.notifyLocked()
	}
	operation.mutex.Unlock()
	operation.cancel()
}

func (operation *toolchainInProcessOperation) stopped() bool {
	operation.observeContext()
	operation.mutex.Lock()
	defer operation.mutex.Unlock()
	return operation.stopReason != ""
}

func (operation *toolchainInProcessOperation) configure(interpreter *interp.Interpreter) error {
	// Capture this interpreter's original typed exit handler. Do not mutate the
	// Symbols map: it aliases native exports. Delegating preserves exit.result
	// inside runGoToolchain and avoids synthetic panic diagnostics.
	exports := interpreter.Symbols("os")
	value := exports["os"]["Exit"]
	if !value.IsValid() {
		return fmt.Errorf("typed interpreter exit is unavailable")
	}
	exit, ok := value.Interface().(func(int))
	if !ok {
		return fmt.Errorf("typed interpreter exit is unavailable")
	}
	if configure := operation.manager.deps.Configure; configure != nil {
		if err := configure(interpreter); err != nil {
			return err
		}
	}
	return interpreter.Use(interp.Exports{"os/os": {"Exit": reflect.ValueOf(func(code int) {
		// Observe only the original handler's private typed signal, then preserve
		// it unchanged. Its internal latch owns concurrent exit ordering. Panic
		// unwinding can run defers; this never calls the host's os.Exit.
		defer func() {
			if recovered := recover(); recovered != nil {
				if _, typed := recovered.(toolchainExitSignal); typed {
					operation.mutex.Lock()
					operation.programExit = true
					operation.mutex.Unlock()
				}
				panic(recovered)
			}
		}()
		exit(code)
	})}})
}

func (operation *toolchainInProcessOperation) execute() {
	result := runResult{ExitCode: 1}
	defer func() {
		if recovered := recover(); recovered != nil {
			fmt.Fprintln(toolchainInProcessWriter{capture: &operation.capture, diagnostic: true}, recovered)
			result.ExitCode = 1
		}
		operation.finish(result)
	}()
	if operation.stopped() {
		return
	}
	parent := operation.manager.policy.TemporaryParent
	info, err := toolchainPathInfo(parent)
	if err == nil && !info.IsDir() {
		err = fmt.Errorf("temporary parent is not a directory")
	}
	if err != nil {
		fmt.Fprintln(toolchainInProcessWriter{capture: &operation.capture, diagnostic: true}, err)
		return
	}
	if operation.stopped() {
		return
	}
	temporary, err := operation.manager.deps.MkdirTemp(parent, "qfli-toolchain-")
	if temporary != "" {
		if !filepath.IsAbs(temporary) || filepath.Clean(temporary) != temporary ||
			filepath.Dir(temporary) != parent || !strings.HasPrefix(filepath.Base(temporary), "qfli-toolchain-") {
			fmt.Fprintln(toolchainInProcessWriter{capture: &operation.capture, diagnostic: true}, "invalid owned temporary child")
			return
		}
		operation.mutex.Lock()
		operation.temporary = temporary
		operation.mutex.Unlock()
	}
	if err != nil {
		fmt.Fprintln(toolchainInProcessWriter{capture: &operation.capture, diagnostic: true}, err)
		return
	}
	if temporary == "" {
		fmt.Fprintln(toolchainInProcessWriter{capture: &operation.capture, diagnostic: true}, "temporary child was not created")
		return
	}
	if operation.stopped() {
		return
	}
	result = operation.manager.deps.Run(operation.context, operation.request.ProjectRoot, operation.request.EntryPath, toolchainRunOptions{
		Args:               operation.request.Args, Stdin: operation.request.Stdin, Environment: operation.request.Environment,
		Stdout:             toolchainInProcessWriter{capture: &operation.capture},
		Stderr:             toolchainInProcessWriter{capture: &operation.capture, diagnostic: true},
		TemporaryDirectory: temporary, configure: operation.configure,
	})
}

func (operation *toolchainInProcessOperation) finish(result runResult) {
	operation.observeContext()
	stdout, stderr, truncated := operation.capture.freeze()
	operation.mutex.Lock()
	operation.result = toolchainInProcessOutcome{
		ExitCode: result.ExitCode, Reason: "receiver_error",
		Stdout:   stdout, Stderr: stderr, OutputTruncated: truncated,
	}
	switch {
	case operation.stopReason != "":
		operation.result.Reason = operation.stopReason
		switch operation.stopReason {
		case "timeout":
			operation.result.ExitCode = 124
		case "cancelled":
			operation.result.ExitCode = 130
		case "close":
			operation.result.ExitCode = 0
		default:
			operation.result.ExitCode = 1
		}
	case result.ExitCode == 0:
		operation.result.Reason = "completed"
	case operation.programExit:
		operation.result.Reason = "program_exit"
	}
	operation.returned = true
	close(operation.executionDone)
	operation.notifyLocked()
	operation.mutex.Unlock()
	operation.cancel()
}

func (operation *toolchainInProcessOperation) beginCleanup() {
	operation.mutex.Lock()
	if !operation.returned || operation.released || operation.cleanupRunning {
		operation.mutex.Unlock()
		return
	}
	operation.cleanupRunning, operation.cleanupError = true, ""
	temporary := operation.temporary
	operation.mutex.Unlock()
	go func() {
		var err error
		if temporary != "" {
			err = operation.manager.deps.RemoveAll(temporary)
		}
		operation.mutex.Lock()
		operation.cleanupRunning = false
		if err != nil {
			operation.cleanupError = err.Error()
		} else {
			operation.released = true
			operation.manager.mutex.Lock()
			if operation.manager.active == operation {
				operation.manager.active = nil
			}
			operation.manager.mutex.Unlock()
		}
		operation.notifyLocked()
		operation.mutex.Unlock()
	}()
}

// Cancellation is a request, not stop proof. The independent wait budget covers
// blocked preparation, native calls and cleanup without releasing the busy slot.
func (operation *toolchainInProcessOperation) stopAndRelease(reason string) toolchainInProcessStopOutcome {
	operation.observeContext()
	operation.requestStop(reason)
	operation.beginCleanup()
	timer := time.NewTimer(operation.manager.policy.StopWait)
	defer timer.Stop()
	for {
		operation.mutex.Lock()
		result := toolchainInProcessStopOutcome{operation.returned, operation.released, operation.cleanupError}
		startCleanup := operation.returned && !operation.released && !operation.cleanupRunning && operation.cleanupError == ""
		changed := operation.changed
		operation.mutex.Unlock()
		if result.OwnedResourcesReleased || result.CleanupError != "" {
			return result
		}
		if startCleanup {
			operation.beginCleanup()
			continue
		}
		select {
		case <-changed:
		case <-timer.C:
			operation.mutex.Lock()
			result = toolchainInProcessStopOutcome{operation.returned, operation.released, operation.cleanupError}
			operation.mutex.Unlock()
			return result
		}
	}
}

// Both writers share one text budget. Only an incomplete UTF-8 suffix (at most
// three bytes per stream) is retained outside the bounded decoded text.
type toolchainInProcessCapture struct {
	mutex     sync.Mutex
	text      [2]strings.Builder
	pending   [2][utf8.UTFMax]byte
	length    [2]int
	used      int
	truncated bool
	frozen    bool
}

type toolchainInProcessWriter struct {
	capture    *toolchainInProcessCapture
	diagnostic bool
}

func (writer toolchainInProcessWriter) Write(data []byte) (int, error) {
	capture := writer.capture
	capture.mutex.Lock()
	defer capture.mutex.Unlock()
	count := len(data)
	stream := 0
	if writer.diagnostic {
		stream = 1
	}
	for (len(data) > 0 || capture.length[stream] > 0) && !capture.frozen && !capture.truncated {
		if capture.length[stream] > 0 {
			for !utf8.FullRune(capture.pending[stream][:capture.length[stream]]) && len(data) > 0 {
				capture.pending[stream][capture.length[stream]] = data[0]
				capture.length[stream]++
				data = data[1:]
			}
			if !utf8.FullRune(capture.pending[stream][:capture.length[stream]]) {
				break
			}
			r, width := utf8.DecodeRune(capture.pending[stream][:capture.length[stream]])
			capture.appendRune(stream, r)
			copy(capture.pending[stream][:], capture.pending[stream][width:capture.length[stream]])
			capture.length[stream] -= width
			continue
		}
		if !utf8.FullRune(data) {
			capture.length[stream] = copy(capture.pending[stream][:], data)
			break
		}
		r, width := utf8.DecodeRune(data)
		capture.appendRune(stream, r)
		data = data[width:]
	}
	return count, nil
}

func (capture *toolchainInProcessCapture) appendRune(stream int, r rune) {
	if capture.truncated {
		return
	}
	width := utf8.RuneLen(r)
	if capture.used+width > 4096 {
		capture.truncated = true
		return
	}
	capture.text[stream].WriteRune(r)
	capture.used += width
}

func (capture *toolchainInProcessCapture) freeze() (string, string, bool) {
	capture.mutex.Lock()
	defer capture.mutex.Unlock()
	if !capture.frozen {
		for stream := range capture.pending {
			for capture.length[stream] > 0 && !capture.truncated {
				r, width := utf8.DecodeRune(capture.pending[stream][:capture.length[stream]])
				capture.appendRune(stream, r)
				copy(capture.pending[stream][:], capture.pending[stream][width:capture.length[stream]])
				capture.length[stream] -= width
			}
			capture.length[stream] = 0
		}
		capture.frozen = true
	}
	return capture.text[0].String(), capture.text[1].String(), capture.truncated
}
