package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const toolchainOperationBridgeTestWait = 5 * time.Second

func toolchainOperationBridgeTestRequest(t *testing.T) []byte {
	t.Helper()
	root := toolchainTestDirectory(t)
	entry := filepath.Join(root, "main.go")
	if err := os.WriteFile(entry, []byte("package main\nfunc main() {}\n"), 0600); err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(map[string]any{
		"projectRoot": root, "entryPath": entry, "argv": []string{},
		"stdinPresent": false, "stdin": "",
	})
	if err != nil {
		t.Fatal(err)
	}
	return encoded
}

func toolchainOperationBridgeTestPort(t *testing.T, deps toolchainInProcessDeps) (*toolchainOperationPort, string) {
	t.Helper()
	parent := toolchainTestDirectory(t)
	return newToolchainOperationPort(deps), parent
}

func toolchainOperationBridgeTestStatus(t *testing.T, port *toolchainOperationPort, token uint64) toolchainOperationSnapshot {
	t.Helper()
	snapshot, err := port.status(token)
	if err != nil {
		t.Fatalf("status(%d) failed: %v", token, err)
	}
	return snapshot
}

func toolchainOperationBridgeTestWaitReturned(t *testing.T, port *toolchainOperationPort, token uint64) toolchainOperationSnapshot {
	t.Helper()
	timer := time.NewTimer(toolchainOperationBridgeTestWait)
	defer timer.Stop()
	ticker := time.NewTicker(time.Millisecond)
	defer ticker.Stop()
	for {
		snapshot := toolchainOperationBridgeTestStatus(t, port, token)
		if snapshot.ExecutionReturned {
			return snapshot
		}
		select {
		case <-timer.C:
			t.Fatalf("operation %d did not return", token)
			return toolchainOperationSnapshot{}
		case <-ticker.C:
		}
	}
}

func toolchainOperationBridgeTestWaitCleanupError(t *testing.T, port *toolchainOperationPort, token uint64) toolchainOperationSnapshot {
	t.Helper()
	timer := time.NewTimer(toolchainOperationBridgeTestWait)
	defer timer.Stop()
	ticker := time.NewTicker(time.Millisecond)
	defer ticker.Stop()
	for {
		snapshot := toolchainOperationBridgeTestStatus(t, port, token)
		if snapshot.CleanupError != "" {
			return snapshot
		}
		select {
		case <-timer.C:
			t.Fatalf("operation %d cleanup error was not retained", token)
			return toolchainOperationSnapshot{}
		case <-ticker.C:
		}
	}
}

func toolchainOperationBridgeTestWaitReleased(t *testing.T, port *toolchainOperationPort, token uint64) toolchainOperationSnapshot {
	t.Helper()
	timer := time.NewTimer(toolchainOperationBridgeTestWait)
	defer timer.Stop()
	ticker := time.NewTicker(time.Millisecond)
	defer ticker.Stop()
	for {
		snapshot := toolchainOperationBridgeTestStatus(t, port, token)
		if snapshot.ResourcesReleased {
			return snapshot
		}
		select {
		case <-timer.C:
			t.Fatalf("operation %d cleanup did not release resources", token)
			return toolchainOperationSnapshot{}
		case <-ticker.C:
		}
	}
}

func TestToolchainOperationRequestDecoderIsClosedStrictAndBounded(t *testing.T) {
	encoded := toolchainOperationBridgeTestRequest(t)
	request, err := decodeToolchainOperationRequest(encoded)
	if err != nil || request.StdinPresent || len(request.Stdin) != 0 || len(request.Args) != 0 || len(request.Environment) != 0 {
		t.Fatalf("valid finite request changed: request=%+v error=%v", request, err)
	}

	root := toolchainTestDirectory(t)
	entry := filepath.Join(root, "main.go")
	rootJSON, _ := json.Marshal(root)
	entryJSON, _ := json.Marshal(entry)
	prefix := fmt.Sprintf(`{"projectRoot":%s,"entryPath":%s,"argv":[],"stdinPresent":true,`, rootJSON, entryJSON)
	invalidUnicode := []byte(prefix + `"stdin":"\uD800"}`)
	invalidNUL := []byte(prefix + `"stdin":"\u0000"}`)
	rawUTF8 := []byte(prefix + `"stdin":"`)
	rawUTF8 = append(rawUTF8, 0xff)
	rawUTF8 = append(rawUTF8, []byte(`"}`)...)
	duplicateEscapedKey := strings.TrimSuffix(string(encoded), "}") + `,"project\u0052oot":"duplicate"}`
	duplicateKey := strings.TrimSuffix(string(encoded), "}") + `,"projectRoot":"duplicate"}`
	unknownKey := strings.TrimSuffix(string(encoded), "}") + `,"extra":true}`
	missingField := fmt.Sprintf(`{"projectRoot":%s,"entryPath":%s,"argv":[],"stdinPresent":false}`, rootJSON, entryJSON)
	arguments := make([]string, 65)
	for index := range arguments {
		arguments[index] = `"x"`
	}
	tooManyArguments := strings.Replace(string(encoded), `"argv":[]`, `"argv":[`+strings.Join(arguments, ",")+`]`, 1)
	oversizedStdin := strings.Replace(string(encoded), `"stdinPresent":false`, `"stdinPresent":true`, 1)
	oversizedStdin = strings.Replace(oversizedStdin, `"stdin":""`, `"stdin":"`+strings.Repeat("x", 4097)+`"`, 1)
	invalidArgument := strings.Replace(string(encoded), `"argv":[]`, `"argv":["bad\uDFFF"]`, 1)
	nulArgument := strings.Replace(string(encoded), `"argv":[]`, `"argv":["bad\u0000value"]`, 1)
	longArgument := strings.Replace(string(encoded), `"argv":[]`, `"argv":["`+strings.Repeat("x", 4097)+`"]`, 1)
	longArguments := make([]string, 5)
	for index := range longArguments {
		longArguments[index] = `"` + strings.Repeat("y", 4096) + `"`
	}
	totalArguments := strings.Replace(string(encoded), `"argv":[]`, `"argv":[`+strings.Join(longArguments, ",")+`]`, 1)
	malformed := []struct {
		name string
		data []byte
	}{
		{"decoded duplicate key", []byte(duplicateEscapedKey)},
		{"duplicate key", []byte(duplicateKey)},
		{"unknown key", []byte(unknownKey)},
		{"missing key", []byte(missingField)},
		{"invalid json", []byte(`{`)},
		{"non-object", []byte(`[]`)},
		{"null field", []byte(strings.Replace(string(encoded), `"stdin":""`, `"stdin":null`, 1))},
		{"wrong stdin presence type", []byte(strings.Replace(string(encoded), `"stdinPresent":false`, `"stdinPresent":"false"`, 1))},
		{"wrong argv type", []byte(strings.Replace(string(encoded), `"argv":[]`, `"argv":{}`, 1))},
		{"too many argv entries", []byte(tooManyArguments)},
		{"oversized stdin", []byte(oversizedStdin)},
		{"unpaired argv surrogate", []byte(invalidArgument)},
		{"nul argv", []byte(nulArgument)},
		{"oversized argv element", []byte(longArgument)},
		{"oversized argv total", []byte(totalArguments)},
		{"lone surrogate", invalidUnicode},
		{"escaped nul", invalidNUL},
		{"invalid raw utf8", rawUTF8},
		{"trailing json", append(append([]byte(nil), encoded...), []byte(`{}`)...)},
	}
	for _, test := range malformed {
		t.Run(test.name, func(t *testing.T) {
			if decoded, err := decodeToolchainOperationRequest(test.data); err == nil {
				t.Fatalf("invalid request accepted: %+v", decoded)
			}
		})
	}

	if padding := toolchainOperationJSONLimit - len(encoded); padding < 0 {
		t.Fatal("valid fixture unexpectedly exceeds request bound")
	} else {
		exact := append(append([]byte(nil), encoded...), []byte(strings.Repeat(" ", padding))...)
		if _, err := decodeToolchainOperationRequest(exact); err != nil {
			t.Fatalf("exact %d-byte request rejected: %v", len(exact), err)
		}
		tooLarge := append(exact, ' ')
		if _, err := decodeToolchainOperationRequest(tooLarge); err == nil {
			t.Fatalf("request over %d bytes was accepted", toolchainOperationJSONLimit)
		}
	}
}

func TestToolchainOperationJSONUsesClosedSuccessAndErrorShapes(t *testing.T) {
	checkKeys := func(t *testing.T, encoded string, expected ...string) map[string]json.RawMessage {
		t.Helper()
		var object map[string]json.RawMessage
		if err := json.Unmarshal([]byte(encoded), &object); err != nil {
			t.Fatal(err)
		}
		if len(object) != len(expected) {
			t.Fatalf("unexpected response fields: %s", encoded)
		}
		for _, key := range expected {
			if _, ok := object[key]; !ok {
				t.Errorf("response omitted %q: %s", key, encoded)
			}
		}
		return object
	}
	snapshot := toolchainOperationSnapshot{Token: 7, Phase: "reserved"}
	object := checkKeys(t, toolchainOperationJSON(snapshot, nil), "ok", "token", "phase", "started", "executionReturned", "resourcesReleased", "outcome", "cleanupError")
	if string(object["ok"]) != "true" || string(object["outcome"]) != "null" || string(object["cleanupError"]) != `""` {
		t.Fatalf("success response omitted explicit empty state: %s", toolchainOperationJSON(snapshot, nil))
	}
	object = checkKeys(t, toolchainOperationJSON(toolchainOperationSnapshot{}, errors.New("unknown operation token")), "ok", "error")
	if string(object["ok"]) != "false" || string(object["error"]) != `"unknown operation token"` {
		t.Fatalf("error response changed shape or text: %s", toolchainOperationJSON(toolchainOperationSnapshot{}, errors.New("unknown operation token")))
	}
}

func TestToolchainOperationStopBeforeCommitAndReserveAnchoredExpiry(t *testing.T) {
	var executions atomic.Int32
	port, parent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{
		Run: func(context.Context, string, string, toolchainRunOptions) runResult {
			executions.Add(1)
			return runResult{}
		},
	})
	reserved, err := port.reserve(parent)
	if err != nil || reserved.Phase != "reserved" || reserved.Started || reserved.ExecutionReturned || reserved.ResourcesReleased {
		t.Fatalf("unexpected reservation: %+v error=%v", reserved, err)
	}
	if _, err := port.stop(reserved.Token, "completed"); err == nil {
		t.Fatal("completed stop accepted before execution returned")
	}
	if _, err := port.commit(reserved.Token, 1000, []byte(`{`)); err == nil {
		t.Fatal("malformed commit accepted")
	}
	if snapshot := toolchainOperationBridgeTestStatus(t, port, reserved.Token); snapshot.Phase != "reserved" || snapshot.Started {
		t.Fatalf("failed commit consumed reservation: %+v", snapshot)
	}
	released, err := port.stop(reserved.Token, "cancel")
	if err != nil || released.Phase != "released" || released.Started || released.ExecutionReturned || !released.ResourcesReleased || released.Outcome != nil {
		t.Fatalf("never-started reservation claimed execution: %+v error=%v", released, err)
	}
	if _, err := port.commit(reserved.Token, 1000, toolchainOperationBridgeTestRequest(t)); err == nil {
		t.Fatal("released reservation accepted a later commit")
	}
	if executions.Load() != 0 {
		t.Fatalf("stop-before-commit executed %d times", executions.Load())
	}
	newReservation, err := port.reserve(parent)
	if err != nil || newReservation.Token == reserved.Token {
		t.Fatalf("released slot was not reusable with a fresh token: %+v error=%v", newReservation, err)
	}
	if _, err := port.stop(newReservation.Token, "cancel"); err != nil {
		t.Fatalf("cleanup of follow-up reservation failed: %v", err)
	}

	now := time.Now()
	var expiredExecutions atomic.Int32
	expiredPort, expiredParent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{
		Run: func(context.Context, string, string, toolchainRunOptions) runResult {
			expiredExecutions.Add(1)
			return runResult{}
		},
	})
	expiredPort.now = func() time.Time { return now }
	queued, err := expiredPort.reserve(expiredParent)
	if err != nil {
		t.Fatal(err)
	}
	now = now.Add(1500 * time.Millisecond)
	if _, err := expiredPort.commit(queued.Token, 1000, toolchainOperationBridgeTestRequest(t)); err == nil || err.Error() != "timeout" {
		t.Fatalf("commit restarted the reserve-anchored deadline: %v", err)
	}
	if snapshot := toolchainOperationBridgeTestStatus(t, expiredPort, queued.Token); snapshot.Phase != "released" || snapshot.Started || snapshot.ExecutionReturned || !snapshot.ResourcesReleased || snapshot.Outcome != nil {
		t.Fatalf("expired queued operation claimed execution: %+v", snapshot)
	}
	if expiredExecutions.Load() != 0 {
		t.Fatalf("expired queued request executed %d times", expiredExecutions.Load())
	}

	now = time.Now()
	expiredReservationPort, expiredReservationParent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{})
	expiredReservationPort.now = func() time.Time { return now }
	reservation, err := expiredReservationPort.reserve(expiredReservationParent)
	if err != nil {
		t.Fatal(err)
	}
	now = now.Add(toolchainOperationReserveLifetime + time.Millisecond)
	snapshot, err := expiredReservationPort.status(reservation.Token)
	if err != nil || snapshot.Phase != "released" || snapshot.Started || snapshot.ExecutionReturned || !snapshot.ResourcesReleased || snapshot.Outcome != nil {
		t.Fatalf("expired reservation did not retain never-started proof: %+v error=%v", snapshot, err)
	}
}

func TestToolchainOperationTokenLifecycleIsSpecificAndStaleStopsAreIsolated(t *testing.T) {
	firstRelease, secondRelease := make(chan struct{}), make(chan struct{})
	var firstOnce, secondOnce sync.Once
	unblockFirst := func() { firstOnce.Do(func() { close(firstRelease) }) }
	unblockSecond := func() { secondOnce.Do(func() { close(secondRelease) }) }
	t.Cleanup(unblockFirst)
	t.Cleanup(unblockSecond)
	entries := make(chan context.Context, 2)
	var executions atomic.Int32
	port, parent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{
		Run: func(ctx context.Context, _, _ string, options toolchainRunOptions) runResult {
			index := executions.Add(1)
			entries <- ctx
			if index == 1 { <-firstRelease } else { <-secondRelease }
			fmt.Fprint(options.Stdout, fmt.Sprintf("run-%d", index))
			return runResult{}
		},
	})
	first, err := port.reserve(parent)
	if err != nil {
		t.Fatal(err)
	}
	port.manager.policy.StopWait = 25 * time.Millisecond
	if _, err := port.reserve(parent); !errors.Is(err, toolchainInProcessBusy) {
		t.Fatalf("singleton slot allowed a second reservation: %v", err)
	}
	if _, err := port.commit(first.Token+99, 10000, toolchainOperationBridgeTestRequest(t)); err == nil {
		t.Fatal("commit accepted a token that was never reserved")
	}
	started, err := port.commit(first.Token, 10000, toolchainOperationBridgeTestRequest(t))
	if err != nil || !started.Started || started.Token != first.Token {
		t.Fatalf("commit did not start its reservation: %+v error=%v", started, err)
	}
	var firstContext context.Context
	select {
	case firstContext = <-entries:
	case <-time.After(toolchainOperationBridgeTestWait): t.Fatal("first executor did not start")
	}
	if _, err := port.status(first.Token+99); err == nil {
		t.Fatal("status disclosed a different operation")
	}
	if _, err := port.stop(first.Token+99, "cancel"); err == nil {
		t.Fatal("stop accepted a different operation token")
	}
	select {
	case <-firstContext.Done():
		t.Fatal("invalid token cancelled active execution")
	default:
	}
	stopStarted := time.Now()
	type stopResult struct {
		snapshot toolchainOperationSnapshot
		err      error
	}
	stopDone := make(chan stopResult, 1)
	go func() {
		snapshot, err := port.stop(first.Token, "cancel")
		stopDone <- stopResult{snapshot, err}
	}()
	var stopped toolchainOperationSnapshot
	select {
	case result := <-stopDone:
		stopped, err = result.snapshot, result.err
	case <-time.After(time.Second):
		t.Fatal("blocked stop exceeded its bounded wait")
	}
	if err != nil || stopped.Phase != "running" || !stopped.Started || stopped.ExecutionReturned || stopped.ResourcesReleased || stopped.Outcome != nil {
		t.Fatalf("bounded stop claimed blocked execution was quiescent: %+v error=%v", stopped, err)
	}
	if time.Since(stopStarted) > time.Second {
		t.Fatal("blocked stop exceeded its bounded wait")
	}
	unblockFirst()
	returned := toolchainOperationBridgeTestWaitReturned(t, port, first.Token)
	if returned.Phase != "returned" || returned.Outcome == nil || returned.Outcome.Reason != "cancelled" || returned.Outcome.ExitCode != 130 || returned.Outcome.Stdout != "run-1" || returned.ResourcesReleased {
		t.Fatalf("status lost actual return or immutable outcome: %+v", returned)
	}
	released, err := port.stop(first.Token, "cancel")
	if err != nil || !released.ExecutionReturned || !released.ResourcesReleased || released.Outcome == nil {
		released = toolchainOperationBridgeTestWaitReleased(t, port, first.Token)
		if !released.ExecutionReturned || !released.ResourcesReleased || released.Outcome == nil {
			t.Fatalf("explicit stop did not prove cleanup: %+v error=%v", released, err)
		}
	}
	firstOutcome := *released.Outcome
	released.Outcome.Stdout = "caller mutation"
	if current := toolchainOperationBridgeTestStatus(t, port, first.Token); current.Outcome == nil || *current.Outcome != firstOutcome {
		t.Fatalf("released snapshot exposed mutable retained outcome: %+v", current)
	}

	second, err := port.reserve(parent)
	if err != nil || second.Token == first.Token {
		t.Fatalf("new operation did not get a distinct token: %+v error=%v", second, err)
	}
	port.manager.policy.StopWait = time.Second
	if _, err := port.commit(second.Token, 10000, toolchainOperationBridgeTestRequest(t)); err != nil {
		t.Fatal(err)
	}
	var secondContext context.Context
	select {
	case secondContext = <-entries:
	case <-time.After(toolchainOperationBridgeTestWait): t.Fatal("second executor did not start")
	}
	if stale, err := port.stop(first.Token, "cancel"); err != nil || !stale.ResourcesReleased || stale.Token != first.Token {
		t.Fatalf("stale stop did not return its retired proof: %+v error=%v", stale, err)
	}
	select { case <-secondContext.Done(): t.Fatal("stale token stopped the newer execution"); default: }
	if snapshot := toolchainOperationBridgeTestStatus(t, port, second.Token); snapshot.Token != second.Token || snapshot.Phase != "running" {
		t.Fatalf("stale stop changed newer operation: %+v", snapshot)
	}
	unblockSecond()
	toolchainOperationBridgeTestWaitReturned(t, port, second.Token)
	final, err := port.stop(second.Token, "completed")
	if err != nil {
		t.Fatal(err)
	}
	if !final.ResourcesReleased {
		final = toolchainOperationBridgeTestWaitReleased(t, port, second.Token)
	}
	if !final.ResourcesReleased || final.Outcome == nil || final.Outcome.Reason != "completed" {
		t.Fatalf("newer token did not complete normally: %+v", final)
	}
}

func TestToolchainOperationConcurrentCommitStartsExecutorOnce(t *testing.T) {
	entered, release := make(chan struct{}), make(chan struct{})
	var releaseOnce sync.Once
	unblock := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(unblock)
	var executionCount atomic.Int32
	port, parent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{
		Run: func(context.Context, string, string, toolchainRunOptions) runResult {
			executionCount.Add(1)
			close(entered)
			<-release
			return runResult{}
		},
	})
	reserved, err := port.reserve(parent)
	if err != nil {
		t.Fatal(err)
	}
	port.manager.policy.StopWait = 25 * time.Millisecond
	encoded := toolchainOperationBridgeTestRequest(t)
	const callers = 12
	start := make(chan struct{})
	type commitResult struct {
		snapshot toolchainOperationSnapshot
		err      error
	}
	results := make(chan commitResult, callers)
	var callersDone sync.WaitGroup
	for range callers {
		callersDone.Add(1)
		go func() {
			defer callersDone.Done()
			<-start
			snapshot, err := port.commit(reserved.Token, 10000, encoded)
			results <- commitResult{snapshot, err}
		}()
	}
	close(start)
	callersDone.Wait()
	close(results)
	wins, errorsSeen := 0, 0
	for result := range results {
		if result.err == nil {
			wins++
			if result.snapshot.Token != reserved.Token || !result.snapshot.Started {
				t.Errorf("winning commit returned another state: %+v", result.snapshot)
			}
		} else {
			errorsSeen++
		}
	}
	if wins != 1 || errorsSeen != callers-1 {
		t.Fatalf("concurrent commit results: successful=%d rejected=%d", wins, errorsSeen)
	}
	select {
	case <-entered:
	case <-time.After(toolchainOperationBridgeTestWait): t.Fatal("winning commit did not enter executor")
	}
	if executionCount.Load() != 1 {
		t.Fatalf("executor started %d times", executionCount.Load())
	}
	unblock()
	port.manager.policy.StopWait = time.Second
	toolchainOperationBridgeTestWaitReturned(t, port, reserved.Token)
	final, err := port.stop(reserved.Token, "completed")
	if err != nil {
		t.Fatal(err)
	}
	if !final.ResourcesReleased {
		final = toolchainOperationBridgeTestWaitReleased(t, port, reserved.Token)
	}
	if !final.ResourcesReleased || final.Outcome == nil || final.Outcome.Reason != "completed" {
		t.Fatalf("successful operation did not retain completion and release proof: %+v", final)
	}
}

func TestToolchainOperationFailedCleanupRetainsOutcomeAndRetries(t *testing.T) {
	var attempts atomic.Int32
	var fail atomic.Bool
	fail.Store(true)
	temporary := make(chan string, 1)
	port, parent := toolchainOperationBridgeTestPort(t, toolchainInProcessDeps{
		Run: func(_ context.Context, _, _ string, options toolchainRunOptions) runResult {
			temporary <- options.TemporaryDirectory
			fmt.Fprint(options.Stdout, "frozen output")
			return runResult{}
		},
		RemoveAll: func(path string) error {
			attempts.Add(1)
			if fail.Load() { return errors.New("injected operation cleanup failure") }
			return os.RemoveAll(path)
		},
	})
	reserved, err := port.reserve(parent)
	if err != nil {
		t.Fatal(err)
	}
	port.manager.policy.StopWait = 25 * time.Millisecond
	_, err = port.commit(reserved.Token, 10000, toolchainOperationBridgeTestRequest(t))
	if err != nil {
		t.Fatal(err)
	}
	returned := toolchainOperationBridgeTestWaitReturned(t, port, reserved.Token)
	if returned.Phase != "returned" || returned.ResourcesReleased || returned.Outcome == nil || returned.Outcome.Stdout != "frozen output" {
		t.Fatalf("outcome was unavailable before explicit cleanup: %+v", returned)
	}
	failed, err := port.stop(reserved.Token, "completed")
	if err != nil {
		t.Fatal(err)
	}
	failed = toolchainOperationBridgeTestWaitCleanupError(t, port, reserved.Token)
	if !failed.ExecutionReturned || failed.ResourcesReleased || !strings.Contains(failed.CleanupError, "injected operation cleanup failure") || failed.Outcome == nil {
		t.Fatalf("cleanup failure lost owned state or frozen outcome: %+v error=%v", failed, err)
	}
	var tempPath string
	select {
	case tempPath = <-temporary:
	case <-time.After(toolchainOperationBridgeTestWait): t.Fatal("executor did not record its owned temporary path")
	}
	if _, err := os.Stat(tempPath); err != nil {
		t.Fatalf("failed cleanup did not retain the operation directory: %v", err)
	}
	before := *failed.Outcome
	fail.Store(false)
	port.manager.policy.StopWait = time.Second
	retried, err := port.stop(reserved.Token, "completed")
	if err != nil || !retried.ExecutionReturned || !retried.ResourcesReleased || retried.CleanupError != "" || retried.Outcome == nil || *retried.Outcome != before {
		t.Fatalf("cleanup retry changed result or failed to release: %+v error=%v", retried, err)
	}
	if attempts.Load() != 2 {
		t.Fatalf("cleanup attempts=%d, want exactly 2", attempts.Load())
	}
	if _, err := os.Stat(tempPath); !os.IsNotExist(err) {
		t.Fatalf("successful retry retained the operation directory: %v", err)
	}
}
