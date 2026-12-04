package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/traefik/yaegi/interp"
)

const toolchainInProcessTestGuard = 10 * time.Second

func toolchainInProcessTestManager(t *testing.T, deps toolchainInProcessDeps) (*toolchainInProcessManager, toolchainInProcessRequest) {
	t.Helper()
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nfunc main() {}\n")
	manager, err := newToolchainInProcessManager(toolchainInProcessPolicy{
		TemporaryParent: toolchainTestDirectory(t),
		StopWait:        30 * time.Millisecond,
	}, deps)
	if err != nil {
		t.Fatal(err)
	}
	return manager, toolchainInProcessRequest{ProjectRoot: project, EntryPath: entry}
}

func toolchainInProcessTestContext(t *testing.T) context.Context {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	t.Cleanup(cancel)
	return ctx
}

func toolchainInProcessTestWait(t *testing.T, signal <-chan struct{}, description string) {
	t.Helper()
	timer := time.NewTimer(toolchainInProcessTestGuard)
	defer timer.Stop()
	select {
	case <-signal:
	case <-timer.C:
		t.Fatalf("timed out waiting for %s", description)
	}
}

func toolchainInProcessTestOpen(t *testing.T, signal <-chan struct{}, description string) {
	t.Helper()
	select {
	case <-signal:
		t.Fatalf("%s closed before owned work finished", description)
	default:
	}
}

func toolchainInProcessTestStart(t *testing.T, manager *toolchainInProcessManager, ctx context.Context, request toolchainInProcessRequest) *toolchainInProcessOperation {
	t.Helper()
	type startResult struct {
		operation *toolchainInProcessOperation
		err       error
	}
	started := make(chan startResult, 1)
	go func() {
		operation, err := manager.start(ctx, request)
		started <- startResult{operation: operation, err: err}
	}()
	select {
	case result := <-started:
		if result.err != nil || result.operation == nil {
			t.Fatalf("start failed: operation=%v error=%v", result.operation, result.err)
		}
		return result.operation
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("start waited for asynchronous execution or preparation")
		return nil
	}
}

func toolchainInProcessTestStop(t *testing.T, operation *toolchainInProcessOperation, reason string) toolchainInProcessStopOutcome {
	t.Helper()
	stopped := make(chan toolchainInProcessStopOutcome, 1)
	go func() { stopped <- operation.stopAndRelease(reason) }()
	select {
	case result := <-stopped:
		return result
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("stop exceeded its bounded wait")
		return toolchainInProcessStopOutcome{}
	}
}

func toolchainInProcessTestOwn(t *testing.T, operation *toolchainInProcessOperation, release ...func()) {
	t.Helper()
	t.Cleanup(func() {
		for _, unblock := range release {
			unblock()
		}
		toolchainInProcessTestStop(t, operation, "cancelled")
		toolchainInProcessTestRelease(t, operation)
	})
}

func toolchainInProcessTestRelease(t *testing.T, operation *toolchainInProcessOperation) {
	t.Helper()
	toolchainInProcessTestWait(t, operation.completion(), "actual execution return")
	timer := time.NewTimer(toolchainInProcessTestGuard)
	defer timer.Stop()
	for {
		released := toolchainInProcessTestStop(t, operation, "completed")
		if !released.ExecutionReturned || released.CleanupError != "" {
			t.Fatalf("execution completion did not permit cleanup: %+v", released)
		}
		if released.OwnedResourcesReleased {
			return
		}
		select {
		case <-timer.C:
			t.Fatal("cleanup did not release owned resources")
		default:
		}
	}
}

func toolchainInProcessTestOutcome(t *testing.T, operation *toolchainInProcessOperation) toolchainInProcessOutcome {
	t.Helper()
	toolchainInProcessTestWait(t, operation.completion(), "operation completion")
	outcome, returned := operation.outcome()
	if !returned {
		t.Fatal("completion closed without an execution outcome")
	}
	toolchainInProcessTestRelease(t, operation)
	return outcome
}

func toolchainInProcessTestBusy(t *testing.T, manager *toolchainInProcessManager, request toolchainInProcessRequest) {
	t.Helper()
	operation, err := manager.start(toolchainInProcessTestContext(t), request)
	if !errors.Is(err, toolchainInProcessBusy) || operation != nil {
		if operation != nil {
			toolchainInProcessTestOwn(t, operation)
		}
		t.Fatalf("owned slot accepted another operation: operation=%v error=%v", operation, err)
	}
}

func TestToolchainInProcessStopRetainsBlockedExecutionAndTemporaryDirectory(t *testing.T) {
	entered := make(chan string, 1)
	release := make(chan struct{})
	var releaseOnce sync.Once
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			entered <- options.TemporaryDirectory
			<-release // This executor deliberately ignores cancellation.
			fmt.Fprint(options.Stdout, "returned")
			return runResult{}
		},
	})
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation, unblock)
	var temporary string
	select {
	case temporary = <-entered:
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("executor did not enter")
	}
	stopped := toolchainInProcessTestStop(t, operation, "cancelled")
	if stopped.ExecutionReturned || stopped.OwnedResourcesReleased || stopped.CleanupError != "" {
		t.Fatalf("cancellation claimed execution or cleanup: %+v", stopped)
	}
	if _, returned := operation.outcome(); returned {
		t.Fatal("outcome became final while executor was blocked")
	}
	toolchainInProcessTestOpen(t, operation.completion(), "completion")
	if _, err := os.Stat(temporary); err != nil {
		t.Fatalf("live executor lost temporary directory: %v", err)
	}
	toolchainInProcessTestBusy(t, manager, request)
	unblock()
	toolchainInProcessTestWait(t, operation.completion(), "actual executor return")
	outcome, returned := operation.outcome()
	if !returned || outcome.Reason != "cancelled" || outcome.ExitCode != 130 || outcome.Stdout != "returned" {
		t.Fatalf("actual return lost the latched cancellation or final output: %+v", outcome)
	}
	if _, err := os.Stat(temporary); err != nil {
		t.Fatalf("completion released temporary storage before explicit cleanup: %v", err)
	}
	toolchainInProcessTestBusy(t, manager, request)
	toolchainInProcessTestRelease(t, operation)
	if _, err := os.Stat(temporary); !os.IsNotExist(err) {
		t.Fatalf("completed operation retained temporary directory: %v", err)
	}
	stopped = toolchainInProcessTestStop(t, operation, "timeout")
	if !stopped.ExecutionReturned || !stopped.OwnedResourcesReleased {
		t.Fatalf("completed operation lost release proof: %+v", stopped)
	}
	if again, returned := operation.outcome(); !returned || again != outcome {
		t.Fatalf("later stop rewrote final outcome: before=%+v after=%+v", outcome, again)
	}
}

func TestToolchainInProcessCleanupAllowsCompletionAndSharesConcurrentStops(t *testing.T) {
	cleaning := make(chan string, 1)
	release := make(chan struct{})
	var releaseOnce sync.Once
	var cleanups atomic.Int32
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(context.Context, string, string, toolchainRunOptions) runResult { return runResult{} },
		RemoveAll: func(directory string) error {
			cleanups.Add(1)
			cleaning <- directory
			<-release
			return os.RemoveAll(directory)
		},
	})
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation, unblock)
	toolchainInProcessTestWait(t, operation.completion(), "execution completion before cleanup")
	if cleanups.Load() != 0 {
		t.Fatal("completion started cleanup before explicit stopAndRelease")
	}
	before, returned := operation.outcome()
	if !returned || before.Reason != "completed" || before.ExitCode != 0 {
		t.Fatalf("execution return was hidden by blocked cleanup: %+v returned=%t", before, returned)
	}
	const callers = 8
	results := make(chan toolchainInProcessStopOutcome, callers)
	start := make(chan struct{})
	for index := 0; index < callers; index++ {
		go func() { <-start; results <- operation.stopAndRelease("cancelled") }()
	}
	close(start)
	var temporary string
	select {
	case temporary = <-cleaning:
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("explicit stop did not enter cleanup")
	}
	for index := 0; index < callers; index++ {
		select {
		case result := <-results:
			if !result.ExecutionReturned || result.OwnedResourcesReleased {
				t.Fatalf("blocked cleanup reported release: %+v", result)
			}
		case <-time.After(toolchainInProcessTestGuard):
			t.Fatal("concurrent stop did not return within its bound")
		}
	}
	if cleanups.Load() != 1 {
		t.Fatalf("concurrent stops launched %d cleanup attempts", cleanups.Load())
	}
	toolchainInProcessTestWait(t, operation.completion(), "execution completion during blocked cleanup")
	if _, err := os.Stat(temporary); err != nil {
		t.Fatalf("cleanup has not returned but its directory vanished: %v", err)
	}
	toolchainInProcessTestBusy(t, manager, request)
	unblock()
	if after := toolchainInProcessTestOutcome(t, operation); after != before {
		t.Fatalf("cleanup/late stops rewrote execution outcome: before=%+v after=%+v", before, after)
	}
	if cleanups.Load() != 1 {
		t.Fatalf("successful cleanup was repeated %d times", cleanups.Load())
	}
}

func TestToolchainInProcessFailedCleanupRetainsSlotAndCanBeRetried(t *testing.T) {
	failed := make(chan struct{})
	temporaryCreated := make(chan string, 1)
	var failedOnce sync.Once
	var fail atomic.Bool
	var attempts atomic.Int32
	fail.Store(true)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			temporaryCreated <- options.TemporaryDirectory
			fmt.Fprint(options.Stdout, "immutable")
			return runResult{}
		},
		RemoveAll: func(directory string) error {
			attempts.Add(1)
			if fail.Load() {
				failedOnce.Do(func() { close(failed) })
				return errors.New("injected cleanup failure")
			}
			return os.RemoveAll(directory)
		},
	})
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation, func() { fail.Store(false) })
	toolchainInProcessTestWait(t, operation.completion(), "execution completion before cleanup")
	var temporary string
	select {
	case temporary = <-temporaryCreated:
	default:
		t.Fatal("cleanup preceded execution setup")
	}
	stopped := toolchainInProcessTestStop(t, operation, "cancelled")
	toolchainInProcessTestWait(t, failed, "explicit cleanup failure")
	if stopped.CleanupError == "" {
		stopped = toolchainInProcessTestStop(t, operation, "cancelled")
	}
	if !stopped.ExecutionReturned || stopped.OwnedResourcesReleased || !strings.Contains(stopped.CleanupError, "injected cleanup failure") {
		t.Fatalf("failed cleanup lost its release/error state: %+v", stopped)
	}
	before, returned := operation.outcome()
	if !returned || before.Reason != "completed" || before.Stdout != "immutable" {
		t.Fatalf("cleanup failure changed execution result: %+v returned=%t", before, returned)
	}
	toolchainInProcessTestWait(t, operation.completion(), "execution completion after cleanup failure")
	if _, err := os.Stat(temporary); err != nil {
		t.Fatalf("failed cleanup lost its owned directory: %v", err)
	}
	toolchainInProcessTestBusy(t, manager, request)
	fail.Store(false)
	stopped = toolchainInProcessTestStop(t, operation, "timeout")
	if !stopped.ExecutionReturned || stopped.CleanupError != "" {
		t.Fatalf("cleanup retry lost execution proof or failed: %+v", stopped)
	}
	if after := toolchainInProcessTestOutcome(t, operation); after != before {
		t.Fatalf("retry rewrote immutable outcome: before=%+v after=%+v", before, after)
	}
	if attempts.Load() < 2 {
		t.Fatalf("failed cleanup was not retried: attempts=%d", attempts.Load())
	}
	if _, err := os.Stat(temporary); !os.IsNotExist(err) {
		t.Fatalf("successful retry retained the owned directory: %v", err)
	}
	if released := toolchainInProcessTestStop(t, operation, "timeout"); !released.ExecutionReturned || !released.OwnedResourcesReleased {
		t.Fatalf("successful retry did not establish release proof: %+v", released)
	}
}

func TestToolchainInProcessStaleStopsCannotCancelOrReleaseTheNextOperation(t *testing.T) {
	type entry struct {
		ctx       context.Context
		temporary string
	}
	entered := make(chan entry, 2)
	firstRelease, secondRelease := make(chan struct{}), make(chan struct{})
	var firstOnce, secondOnce sync.Once
	var executions atomic.Int32
	unblockFirst := func() { firstOnce.Do(func() { close(firstRelease) }) }
	unblockSecond := func() { secondOnce.Do(func() { close(secondRelease) }) }
	t.Cleanup(unblockFirst)
	t.Cleanup(unblockSecond)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(ctx context.Context, _, _ string, options toolchainRunOptions) runResult {
			index := executions.Add(1)
			entered <- entry{ctx: ctx, temporary: options.TemporaryDirectory}
			if index == 1 {
				<-firstRelease
			} else {
				<-secondRelease
			}
			return runResult{}
		},
	})
	first := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, first, unblockFirst)
	select {
	case <-entered:
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("first execution did not enter")
	}
	if result := toolchainInProcessTestStop(t, first, "cancelled"); result.ExecutionReturned || result.OwnedResourcesReleased {
		t.Fatalf("blocked first operation reported release: %+v", result)
	}
	unblockFirst()
	firstOutcome := toolchainInProcessTestOutcome(t, first)
	second := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, second, unblockSecond)
	var active entry
	select {
	case active = <-entered:
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("second execution did not enter")
	}
	const staleCallers = 16
	results := make(chan toolchainInProcessStopOutcome, staleCallers)
	for index := 0; index < staleCallers; index++ {
		go func() { results <- first.stopAndRelease("timeout") }()
	}
	for index := 0; index < staleCallers; index++ {
		select {
		case result := <-results:
			if !result.ExecutionReturned || !result.OwnedResourcesReleased {
				t.Fatalf("stale operation lost its own release proof: %+v", result)
			}
		case <-time.After(toolchainInProcessTestGuard):
			t.Fatal("stale stop did not return")
		}
	}
	if err := active.ctx.Err(); err != nil {
		t.Fatalf("stale operation cancelled the current execution: %v", err)
	}
	if _, err := os.Stat(active.temporary); err != nil {
		t.Fatalf("stale operation removed current temporary directory: %v", err)
	}
	toolchainInProcessTestOpen(t, second.completion(), "second completion")
	toolchainInProcessTestBusy(t, manager, request)
	unblockSecond()
	if outcome := toolchainInProcessTestOutcome(t, second); outcome.Reason != "completed" || outcome.ExitCode != 0 {
		t.Fatalf("stale operation changed current outcome: %+v", outcome)
	}
	if outcome, _ := first.outcome(); outcome != firstOutcome {
		t.Fatalf("stale stop changed prior outcome: before=%+v after=%+v", firstOutcome, outcome)
	}
}

func TestToolchainInProcessOriginalDeadlineExpiresDuringPreparation(t *testing.T) {
	preparing, release := make(chan struct{}), make(chan struct{})
	var releaseOnce sync.Once
	var launches atomic.Int32
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		MkdirTemp: func(parent, pattern string) (string, error) {
			close(preparing)
			<-release
			return os.MkdirTemp(parent, pattern)
		},
		Run: func(context.Context, string, string, toolchainRunOptions) runResult {
			launches.Add(1)
			return runResult{}
		},
	})
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	operation := toolchainInProcessTestStart(t, manager, ctx, request)
	toolchainInProcessTestOwn(t, operation, unblock)
	toolchainInProcessTestWait(t, preparing, "preparation entry")
	toolchainInProcessTestWait(t, ctx.Done(), "original deadline")
	stopped := toolchainInProcessTestStop(t, operation, "timeout")
	if stopped.ExecutionReturned || stopped.OwnedResourcesReleased {
		t.Fatalf("blocked preparation reported return/release: %+v", stopped)
	}
	toolchainInProcessTestOpen(t, operation.completion(), "completion")
	toolchainInProcessTestBusy(t, manager, request)
	unblock()
	outcome := toolchainInProcessTestOutcome(t, operation)
	if launches.Load() != 0 || outcome.Reason != "timeout" || outcome.ExitCode != 124 {
		t.Fatalf("preparation reset the execution deadline: launches=%d outcome=%+v", launches.Load(), outcome)
	}
}

func TestToolchainInProcessRejectsCancelledExpiredAndUnboundedStarts(t *testing.T) {
	var scheduled, prepared, launched atomic.Int32
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Schedule: func(run func()) { scheduled.Add(1); run() },
		MkdirTemp: func(parent, pattern string) (string, error) {
			prepared.Add(1)
			return os.MkdirTemp(parent, pattern)
		},
		Run: func(context.Context, string, string, toolchainRunOptions) runResult {
			launched.Add(1)
			return runResult{}
		},
	})
	cancelled, cancel := context.WithTimeout(context.Background(), time.Minute)
	cancel()
	expired, expire := context.WithDeadline(context.Background(), time.Now().Add(-time.Second))
	defer expire()
	for name, ctx := range map[string]context.Context{
		"cancelled": cancelled,
		"expired":   expired,
		"unbounded": context.Background(),
	} {
		t.Run(name, func(t *testing.T) {
			operation, err := manager.start(ctx, request)
			if operation != nil || err == nil {
				if operation != nil {
					toolchainInProcessTestOwn(t, operation)
				}
				t.Fatalf("invalid context accepted: operation=%v error=%v", operation, err)
			}
		})
	}
	if scheduled.Load() != 0 || prepared.Load() != 0 || launched.Load() != 0 {
		t.Fatalf("rejected starts did work: schedule=%d preparation=%d execution=%d", scheduled.Load(), prepared.Load(), launched.Load())
	}
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation)
	if outcome := toolchainInProcessTestOutcome(t, operation); outcome.Reason != "completed" {
		t.Fatalf("rejected starts retained the slot: %+v", outcome)
	}
}

func TestToolchainInProcessSnapshotsInputArgsAndEnvironmentBeforeScheduling(t *testing.T) {
	scheduled, release := make(chan struct{}), make(chan struct{})
	temporaryCreated := make(chan string, 1)
	var releaseOnce sync.Once
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Schedule: func(run func()) {
			close(scheduled)
			<-release
			run()
		},
		MkdirTemp: func(parent, pattern string) (string, error) {
			directory, err := os.MkdirTemp(parent, pattern)
			if err == nil {
				temporaryCreated <- directory
			}
			return directory, err
		},
	})
	nested := filepath.Join(request.ProjectRoot, "nested")
	if err := os.Mkdir(nested, 0700); err != nil {
		t.Fatal(err)
	}
	request.EntryPath = filepath.Join(nested, "chosen.go")
	writeGoSource(t, request.EntryPath, `package main
import ("fmt"; "io"; "os"; "path/filepath")
func main() {
 data, err := io.ReadAll(os.Stdin); if err != nil { panic(err) }
 next := make([]byte, 1); n, err := os.Stdin.Read(next)
 eof := n == 0 && err == io.EOF
 cwd, _ := os.Getwd()
 file, err := os.CreateTemp("", "inprocess-"); if err != nil { panic(err) }
 file.Close()
 fmt.Printf("%q|%q|%t|%t|%t|%t|%t|%s", string(data), os.Args[1:], eof, cwd == os.Getenv("EXPECTED_ROOT"), filepath.Dir(file.Name()) == os.TempDir(), os.TempDir() == os.Getenv("TMPDIR"), os.Args[0] == os.Getenv("EXPECTED_ENTRY"), os.Getenv("SESSION_VALUE"))
 fmt.Fprint(os.Stderr, "diagnostic")
 os.Setenv("SESSION_VALUE", "interpreted")
}`)
	request.StdinPresent, request.Stdin = true, []byte("before 世界\n")
	request.Args = []string{"one two", "三", ""}
	request.Environment = []string{
		"SESSION_VALUE=before",
		"EXPECTED_ROOT=" + request.ProjectRoot,
		"EXPECTED_ENTRY=" + request.EntryPath,
		"TMPDIR=caller-value",
	}
	beforeCwd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	beforeTemp, beforeSession := os.Getenv("TMPDIR"), os.Getenv("SESSION_VALUE")
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation, unblock)
	toolchainInProcessTestWait(t, scheduled, "scheduled worker")
	request.Stdin[0] = 'X'
	request.Args[0] = "changed argument"
	request.Environment[0] = "SESSION_VALUE=changed"
	unblock()
	outcome := toolchainInProcessTestOutcome(t, operation)
	want := fmt.Sprintf("%q|%q|true|true|true|true|true|before", "before 世界\n", []string{"one two", "三", ""})
	if outcome.Reason != "completed" || outcome.ExitCode != 0 || outcome.Stdout != want || outcome.Stderr != "diagnostic" {
		t.Fatalf("snapshot or project/session semantics changed: %+v want_stdout=%q", outcome, want)
	}
	afterCwd, err := os.Getwd()
	if err != nil || afterCwd != beforeCwd || os.Getenv("TMPDIR") != beforeTemp || os.Getenv("SESSION_VALUE") != beforeSession {
		t.Fatalf("interpreter changed host cwd/environment: cwd=%q error=%v", afterCwd, err)
	}
	select {
	case temporary := <-temporaryCreated:
		if _, err := os.Stat(temporary); !os.IsNotExist(err) {
			t.Fatalf("session scratch survived completion: %v", err)
		}
	default:
		t.Fatal("execution did not create an owned session directory")
	}
	if _, err := os.Stat(filepath.Join(request.ProjectRoot, ".qfli")); !os.IsNotExist(err) {
		t.Fatalf("in-process run used standalone temporary storage: %v", err)
	}
}

func TestToolchainInProcessAbsentAndExplicitEmptyInputBothReachEOF(t *testing.T) {
	for _, present := range []bool{false, true} {
		t.Run(fmt.Sprintf("present=%t", present), func(t *testing.T) {
			manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{})
			request.StdinPresent = present
			if present {
				request.Stdin = []byte{}
			}
			writeGoSource(t, request.EntryPath, "package main\nimport (\"fmt\"; \"io\"; \"os\")\nfunc main() { data, err := io.ReadAll(os.Stdin); next := make([]byte, 1); n, eof := os.Stdin.Read(next); fmt.Print(len(data), err == nil, n == 0, eof == io.EOF) }\n")
			operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
			toolchainInProcessTestOwn(t, operation)
			if outcome := toolchainInProcessTestOutcome(t, operation); outcome.Reason != "completed" || outcome.Stdout != "0 true true true" || outcome.Stderr != "" {
				t.Fatalf("finite empty input did not reach EOF: %+v", outcome)
			}
		})
	}
}

func TestToolchainInProcessRejectsInputBeforeSchedulingAndAcceptsExactLimits(t *testing.T) {
	var scheduled atomic.Int32
	observed := make(chan toolchainRunOptions, 1)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Schedule: func(run func()) { scheduled.Add(1); run() },
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			observed <- options
			return runResult{}
		},
	})
	cases := []struct {
		name   string
		mutate func(*toolchainInProcessRequest)
	}{
		{"absent-with-bytes", func(request *toolchainInProcessRequest) { request.Stdin = []byte("x") }},
		{"stdin-overflow", func(request *toolchainInProcessRequest) { request.StdinPresent = true; request.Stdin = []byte(strings.Repeat("x", 4097)) }},
		{"stdin-invalid-utf8", func(request *toolchainInProcessRequest) { request.StdinPresent = true; request.Stdin = []byte{0xff} }},
		{"stdin-nul", func(request *toolchainInProcessRequest) { request.StdinPresent = true; request.Stdin = []byte{0} }},
		{"argv-count", func(request *toolchainInProcessRequest) { request.Args = make([]string, 65) }},
		{"argv-single-bytes", func(request *toolchainInProcessRequest) { request.Args = []string{strings.Repeat("x", 4097)} }},
		{"argv-total-bytes", func(request *toolchainInProcessRequest) { request.Args = []string{strings.Repeat("x", 4096), strings.Repeat("x", 4096), strings.Repeat("x", 4096), strings.Repeat("x", 4096), "x"} }},
		{"argv-invalid-utf8", func(request *toolchainInProcessRequest) { request.Args = []string{string([]byte{0xff})} }},
		{"argv-nul", func(request *toolchainInProcessRequest) { request.Args = []string{"before\x00after"} }},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			invalid := request
			test.mutate(&invalid)
			operation, err := manager.start(toolchainInProcessTestContext(t), invalid)
			if err == nil || operation != nil {
				if operation != nil {
					toolchainInProcessTestOwn(t, operation)
				}
				t.Fatalf("invalid input accepted: operation=%v error=%v", operation, err)
			}
		})
	}
	if scheduled.Load() != 0 {
		t.Fatalf("rejected input scheduled %d executions", scheduled.Load())
	}
	request.StdinPresent, request.Stdin = true, []byte(strings.Repeat("界", 1365)+"x")
	request.Args = make([]string, 64)
	for index := 0; index < 4; index++ {
		request.Args[index] = strings.Repeat("界", 1365) + "x"
	}
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation)
	if outcome := toolchainInProcessTestOutcome(t, operation); outcome.Reason != "completed" || outcome.ExitCode != 0 {
		t.Fatalf("exact input limits were rejected: %+v", outcome)
	}
	select {
	case options := <-observed:
		if len(options.Stdin) != 4096 || len(options.Args) != 64 {
			t.Fatalf("exact input limits were altered: stdin=%d argc=%d", len(options.Stdin), len(options.Args))
		}
		total := 0
		for _, argument := range options.Args {
			total += len(argument)
		}
		if total != 16384 {
			t.Fatalf("argv byte budget was altered: total=%d", total)
		}
	default:
		t.Fatal("valid boundary never reached executor")
	}
}

type toolchainInProcessTestWrite struct {
	stderr bool
	data   []byte
}

func toolchainInProcessTestCapture(t *testing.T, writes []toolchainInProcessTestWrite) toolchainInProcessOutcome {
	t.Helper()
	failures := make(chan error, 1)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			var failure error
			for _, write := range writes {
				var writer io.Writer = options.Stdout
				if write.stderr {
					writer = options.Stderr
				}
				if n, err := writer.Write(write.data); n != len(write.data) || err != nil {
					failure = fmt.Errorf("write returned n=%d error=%v for %d input bytes", n, err, len(write.data))
				}
			}
			failures <- failure
			return runResult{}
		},
	})
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation)
	outcome := toolchainInProcessTestOutcome(t, operation)
	if err := <-failures; err != nil {
		t.Fatal(err)
	}
	if outcome.Reason != "completed" || outcome.ExitCode != 0 {
		t.Fatalf("output retention changed executor result: %+v", outcome)
	}
	if !utf8.ValidString(outcome.Stdout) || !utf8.ValidString(outcome.Stderr) || len(outcome.Stdout)+len(outcome.Stderr) > 4096 {
		t.Fatalf("output violates text/shared-byte bounds: %+v", outcome)
	}
	return outcome
}

func TestToolchainInProcessOutputSharesOneStickyByteBudget(t *testing.T) {
	stdout, stderr := strings.Repeat("a", 2048), strings.Repeat("b", 2048)
	for _, overflow := range []bool{false, true} {
		t.Run(fmt.Sprintf("overflow=%t", overflow), func(t *testing.T) {
			writes := []toolchainInProcessTestWrite{
				{data: []byte(stdout)},
				{stderr: true, data: []byte(stderr)},
			}
			if overflow {
				writes = append(writes, toolchainInProcessTestWrite{data: []byte(strings.Repeat("discarded", 1024))}, toolchainInProcessTestWrite{stderr: true, data: []byte("also discarded")})
			}
			outcome := toolchainInProcessTestCapture(t, writes)
			if outcome.Stdout != stdout || outcome.Stderr != stderr || outcome.OutputTruncated != overflow {
				t.Fatalf("streams used separate budgets or lost exact-fit status: %+v", outcome)
			}
		})
	}
	outcome := toolchainInProcessTestCapture(t, []toolchainInProcessTestWrite{
		{data: []byte(strings.Repeat("a", 4095))},
		{stderr: true, data: []byte("界")},
		{data: []byte("Z")},
	})
	if outcome.Stdout != strings.Repeat("a", 4095) || outcome.Stderr != "" || !outcome.OutputTruncated {
		t.Fatalf("overflow split a rune or resumed after truncation: %+v", outcome)
	}
}

func TestToolchainInProcessOutputDecodesIndependentIncrementalUTF8Streams(t *testing.T) {
	outcome := toolchainInProcessTestCapture(t, []toolchainInProcessTestWrite{
		{data: []byte{0xe4, 0xb8}},
		{stderr: true, data: []byte("E")},
		{data: []byte{0x96}},
		{stderr: true, data: []byte{0xff, 0xfe}},
		{data: []byte{0xf0, 0x9f}},
	})
	if outcome.Stdout != "世��" || outcome.Stderr != "E��" || outcome.OutputTruncated {
		t.Fatalf("split/invalid/EOF bytes were not normalized per stream: %+v", outcome)
	}
	outcome = toolchainInProcessTestCapture(t, []toolchainInProcessTestWrite{{data: []byte(strings.Repeat(string([]byte{0xff}), 4096))}})
	if outcome.Stdout != strings.Repeat("�", 1365) || outcome.Stderr != "" || !outcome.OutputTruncated {
		t.Fatalf("replacement text escaped the shared UTF-8 byte budget: %+v", outcome)
	}
}

func TestToolchainInProcessConcurrentStreamsRetainTheirOwnUTF8Tails(t *testing.T) {
	failures := make(chan error, 2)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			var workers sync.WaitGroup
			start := make(chan struct{})
			for _, stream := range []struct {
				writer io.Writer
				text   string
			}{{options.Stdout, "世"}, {options.Stderr, "🙂"}} {
				workers.Add(1)
				go func(writer io.Writer, text string) {
					defer workers.Done()
					<-start
					for repetition := 0; repetition < 64; repetition++ {
						for _, value := range []byte(text) {
							if n, err := writer.Write([]byte{value}); n != 1 || err != nil {
								failures <- fmt.Errorf("single-byte write returned n=%d error=%v", n, err)
								return
							}
						}
					}
				}(stream.writer, stream.text)
			}
			close(start)
			workers.Wait()
			close(failures)
			return runResult{}
		},
	})
	operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
	toolchainInProcessTestOwn(t, operation)
	outcome := toolchainInProcessTestOutcome(t, operation)
	for err := range failures {
		t.Error(err)
	}
	if outcome.Reason != "completed" || outcome.Stdout != strings.Repeat("世", 64) || outcome.Stderr != strings.Repeat("🙂", 64) || outcome.OutputTruncated {
		t.Fatalf("concurrent writers crossed stream tails: %+v", outcome)
	}
}

func TestToolchainInProcessTypedExitCodesPreserveActualProgramOutput(t *testing.T) {
	for _, code := range []int{0, 1, 7, 124, 130, 255} {
		t.Run(fmt.Sprint(code), func(t *testing.T) {
			manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{})
			writeGoSource(t, request.EntryPath, fmt.Sprintf("package main\nimport (\"fmt\"; \"os\")\nfunc main() { fmt.Print(\"actual stdout\"); fmt.Fprint(os.Stderr, \"actual stderr\"); os.Exit(%d); fmt.Print(\"after exit\") }\n", code))
			operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
			toolchainInProcessTestOwn(t, operation)
			outcome := toolchainInProcessTestOutcome(t, operation)
			reason := "program_exit"
			if code == 0 {
				reason = "completed"
			}
			if outcome.Reason != reason || outcome.ExitCode != code || outcome.Stdout != "actual stdout" || outcome.Stderr != "actual stderr" || outcome.OutputTruncated {
				t.Fatalf("typed os.Exit(%d) gained a synthetic diagnostic or stop reason: %+v", code, outcome)
			}
		})
	}
}

func TestToolchainInProcessDependencyInitializerExitIsTyped(t *testing.T) {
	for _, code := range []int{0, 7} {
		t.Run(fmt.Sprint(code), func(t *testing.T) {
			manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{})
			library := filepath.Join(request.ProjectRoot, "localpkg")
			if err := os.Mkdir(library, 0700); err != nil {
				t.Fatal(err)
			}
			writeGoSource(t, request.EntryPath, "package main\nimport (\"fmt\"; _ \"qfli-project/localpkg\")\nfunc main() { fmt.Print(\"main must not run\") }\n")
			writeGoSource(t, filepath.Join(library, "library.go"), fmt.Sprintf("package localpkg\nimport (\"fmt\"; \"os\")\nfunc init() { fmt.Print(\"init stdout\"); fmt.Fprint(os.Stderr, \"init stderr\"); os.Exit(%d) }\n", code))
			operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
			toolchainInProcessTestOwn(t, operation)
			outcome := toolchainInProcessTestOutcome(t, operation)
			reason := "program_exit"
			if code == 0 {
				reason = "completed"
			}
			if outcome.Reason != reason || outcome.ExitCode != code || outcome.Stdout != "init stdout" || outcome.Stderr != "init stderr" {
				t.Fatalf("dependency initializer exit was misclassified or gained diagnostic output: %+v", outcome)
			}
		})
	}
}

func TestToolchainInProcessPanicExitTextInvalidExitAndSyntaxAreReceiverErrors(t *testing.T) {
	cases := []struct {
		name   string
		source string
		text   string
	}{
		{"ordinary-panic", "package main\nfunc main() { panic(\"ordinary panic\") }\n", "ordinary panic"},
		{"forged-exit-text", "package main\nfunc main() { panic(\"os.Exit(7)\") }\n", "os.Exit(7)"},
		{"forged-exit-kind", "package main\nfunc main() { panic(\"program_exit: 124\") }\n", "program_exit: 124"},
		{"negative-exit", "package main\nimport \"os\"\nfunc main() { os.Exit(-1) }\n", "os.Exit"},
		{"oversized-exit", "package main\nimport \"os\"\nfunc main() { os.Exit(256) }\n", "os.Exit"},
		{"source-syntax", "package main\nfunc main( {\n", ""},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{})
			writeGoSource(t, request.EntryPath, test.source)
			operation := toolchainInProcessTestStart(t, manager, toolchainInProcessTestContext(t), request)
			toolchainInProcessTestOwn(t, operation)
			outcome := toolchainInProcessTestOutcome(t, operation)
			if outcome.Reason != "receiver_error" || outcome.ExitCode == 0 || outcome.Stdout != "" || outcome.Stderr == "" || (test.text != "" && !strings.Contains(outcome.Stderr, test.text)) {
				t.Fatalf("source failure forged program exit or lost its diagnostic: %+v", outcome)
			}
		})
	}
}

func TestToolchainInProcessCompiledCallCancellationWaitsForReturnAndIsolatesRunGo(t *testing.T) {
	entered, release, nativeReturned := make(chan struct{}), make(chan struct{}), make(chan struct{})
	temporaryCreated := make(chan string, 1)
	var releaseOnce sync.Once
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	manager, request := toolchainInProcessTestManager(t, toolchainInProcessDeps{
		MkdirTemp: func(parent, pattern string) (string, error) {
			directory, err := os.MkdirTemp(parent, pattern)
			if err == nil {
				temporaryCreated <- directory
			}
			return directory, err
		},
		Configure: func(interpreter *interp.Interpreter) error {
			return interpreter.Use(interp.Exports{"inprocessbridge/inprocessbridge": {
				"Block": reflect.ValueOf(func() {
					close(entered)
					<-release
					close(nativeReturned)
				}),
			}})
		},
	})
	request.Args = []string{"session argument"}
	request.StdinPresent, request.Stdin = true, []byte("session input")
	request.Environment = []string{"SESSION_VALUE=session"}
	writeGoSource(t, request.EntryPath, "package main\nimport (\"fmt\"; \"os\"; \"inprocessbridge\")\nfunc main() { fmt.Print(\"inprocess-before\"); fmt.Fprint(os.Stderr, \"native diagnostic;\"); inprocessbridge.Block(); fmt.Print(\"after cancellation\") }\n")
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	operation := toolchainInProcessTestStart(t, manager, ctx, request)
	toolchainInProcessTestOwn(t, operation, unblock)
	toolchainInProcessTestWait(t, entered, "real compiled Yaegi call")
	var temporary string
	select {
	case temporary = <-temporaryCreated:
	default:
		t.Fatal("native call entered before session preparation")
	}
	ordinaryProject := toolchainTestDirectory(t)
	ordinaryPackage := filepath.Join(ordinaryProject, "nested")
	if err := os.Mkdir(ordinaryPackage, 0700); err != nil {
		t.Fatal(err)
	}
	ordinaryEntry := filepath.Join(ordinaryPackage, "main.go")
	writeGoSource(t, ordinaryEntry, "package main\nimport (\"fmt\"; \"os\"; \"path/filepath\")\nfunc main() { cwd, _ := os.Getwd(); fmt.Printf(\"ordinary|%t|%t|%d\", cwd == filepath.Dir(os.Args[0]), os.TempDir() == filepath.Join(filepath.Dir(cwd), \".qfli\", \"tmp\"), len(os.Args)); os.Exit(7) }\n")
	ordinaryDone := make(chan runResult, 1)
	go func() { ordinaryDone <- runGo(ordinaryProject, ordinaryEntry) }()
	select {
	case result := <-ordinaryDone:
		if result.ExitCode != 1 || result.Stdout != "ordinary|true|true|1" || !strings.Contains(result.Stderr, "os.Exit(7)") {
			t.Fatalf("in-process configuration leaked into ordinary runGo: %+v", result)
		}
	case <-time.After(toolchainInProcessTestGuard):
		t.Fatal("ordinary runGo was blocked by an unrelated compiled call")
	}
	cancel()
	stopped := toolchainInProcessTestStop(t, operation, "cancelled")
	if stopped.ExecutionReturned || stopped.OwnedResourcesReleased {
		t.Fatalf("cancellation claimed a blocked compiled call had returned: %+v", stopped)
	}
	toolchainInProcessTestOpen(t, nativeReturned, "native return signal")
	toolchainInProcessTestOpen(t, operation.completion(), "completion")
	if _, err := os.Stat(temporary); err != nil {
		t.Fatalf("blocked compiled call lost session temporary storage: %v", err)
	}
	toolchainInProcessTestBusy(t, manager, request)
	unblock()
	outcome := toolchainInProcessTestOutcome(t, operation)
	toolchainInProcessTestWait(t, nativeReturned, "actual native return")
	if outcome.Reason != "cancelled" || outcome.ExitCode != 130 || outcome.Stdout != "inprocess-before" || !strings.HasPrefix(outcome.Stderr, "native diagnostic;") {
		t.Fatalf("compiled-call cancellation did not retain observed output/state: %+v", outcome)
	}
	if _, err := os.Stat(temporary); !os.IsNotExist(err) {
		t.Fatalf("returned compiled call retained session directory: %v", err)
	}
}
