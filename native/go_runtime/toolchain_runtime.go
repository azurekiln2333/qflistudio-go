package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"sync"
	"unicode/utf8"

	"github.com/traefik/yaegi/interp"
)

// toolchainRunOptions is private to the cross-app evaluator. The worker adapter
// owns protocol validation, process isolation, output limits and hard deadlines.
// Stdin is a finite byte slice: the interpreter cannot inherit the host's input.
type toolchainRunOptions struct {
	Args               []string
	Stdin              []byte
	Stdout             io.Writer
	Stderr             io.Writer
	Environment        []string
	TemporaryDirectory string
	source             fs.FS
	processExit        func(int)
	configure          func(*interp.Interpreter) error
}

// runGoToolchain streams output and returns only execution metadata. It never
// changes the process cwd or environment. A cancelled context still waits for
// entered native calls; the worker's parent must enforce process-tree deadlines.
func runGoToolchain(ctx context.Context, project, entry string, options toolchainRunOptions) runResult {
	if options.Stdout == nil || options.Stderr == nil {
		return runResult{Stderr: "cross-app execution requires stdout and stderr writers", ExitCode: 127}
	}
	streams := &toolchainStreams{stdout: options.Stdout, stderr: options.Stderr}
	stdout := toolchainWriter{streams: streams}
	stderr := toolchainWriter{streams: streams, diagnostic: true}
	fail := func(err error) runResult {
		fmt.Fprintln(stderr, err)
		return runResult{ExitCode: 127}
	}
	if err := validateToolchainInput(options); err != nil {
		return fail(err)
	}
	if options.source == nil {
		projectInfo, err := toolchainPathInfo(project)
		if err != nil {
			return fail(err)
		}
		if !projectInfo.IsDir() {
			return fail(fmt.Errorf("project root is not a directory"))
		}
		temporaryInfo, err := toolchainPathInfo(options.TemporaryDirectory)
		if err != nil {
			return fail(err)
		}
		if !temporaryInfo.IsDir() {
			return fail(fmt.Errorf("session temporary path is not a directory"))
		}
	}
	if !filepath.IsAbs(entry) || filepath.Clean(entry) != entry {
		return fail(fmt.Errorf("entry path must be clean and absolute"))
	}
	project = filepath.Clean(project)
	temporary := filepath.Clean(options.TemporaryDirectory)

	runContext, cancel := context.WithCancel(ctx)
	defer cancel()
	exit := &toolchainExitState{cancel: cancel}
	var stdin io.Reader = bytes.NewReader(options.Stdin)
	var output io.Writer = stdout
	var diagnostics io.Writer = stderr
	environment := make([]string, 0, len(options.Environment)+1)
	for _, variable := range options.Environment {
		if !strings.HasPrefix(variable, "TMPDIR=") {
			environment = append(environment, variable)
		}
	}
	environment = append(environment, "TMPDIR="+temporary)
	source := options.source
	if source == nil {
		source = toolchainSourceFS{root: project}
	}
	exitFunction := exit.request
	if options.processExit != nil {
		exitFunction = func(code int) {
			if code < 0 || code > 255 {
				panic(fmt.Errorf("os.Exit code must be between 0 and 255"))
			}
			options.processExit(code)
			panic("worker process exit returned")
		}
	}
	result := runGoWithOptions(runContext, project, entry, &goExecutionOptions{
		stdin:              stdin,
		stdout:             output,
		stderr:             diagnostics,
		args:               append([]string(nil), options.Args...),
		environment:        environment,
		workingDirectory:   project,
		temporaryDirectory: temporary,
		source:             source,
		configure: func(interpreter *interp.Interpreter) error {
			// Override these values after stdlib's descriptor-only defaults.
			// Keep the symbols per interpreter; never alter stdlib.Symbols.
			symbols := map[string]reflect.Value{
				"Stdin":  reflect.ValueOf(&stdin).Elem(),
				"Stdout": reflect.ValueOf(&output).Elem(),
				"Stderr": reflect.ValueOf(&diagnostics).Elem(),
				"Exit":   reflect.ValueOf(exitFunction),
			}
			if options.processExit != nil {
				// The isolated worker owns these raw files. Preserve Fd/Write
				// methods; the parent drains and serializes both output pipes.
				if file, ok := options.Stdout.(*os.File); ok {
					symbols["Stdout"] = reflect.ValueOf(&file).Elem()
				}
				if file, ok := options.Stderr.(*os.File); ok {
					symbols["Stderr"] = reflect.ValueOf(&file).Elem()
				}
			}
			if err := interpreter.Use(interp.Exports{"os/os": symbols}); err != nil {
				return err
			}
			if options.configure != nil {
				return options.configure(interpreter)
			}
			return nil
		},
		exitCode: exit.result,
	})
	// Preparation errors precede the evaluator's stream setup.
	if result.Stderr != "" {
		fmt.Fprintln(stderr, result.Stderr)
		result.Stderr = ""
	}
	if err := streams.error(); err != nil {
		// A failed output sink is an execution failure even if the program
		// ignored fmt/io's write error or explicitly requested exit zero.
		result.ExitCode = 1
	}
	return result
}

func validateToolchainInput(options toolchainRunOptions) error {
	if len(options.Stdin) > 1024*1024 {
		return fmt.Errorf("stdin exceeds 1 MiB")
	}
	if len(options.Args) > 64 {
		return fmt.Errorf("argv exceeds 64 arguments")
	}
	total := 0
	for _, argument := range options.Args {
		if !utf8.ValidString(argument) || strings.ContainsRune(argument, 0) {
			return fmt.Errorf("argv must contain UTF-8 strings without NUL")
		}
		if len(argument) > 4096 {
			return fmt.Errorf("argument exceeds 4 KiB")
		}
		total += len(argument)
	}
	if total > 16384 {
		return fmt.Errorf("argv exceeds 16 KiB")
	}
	return nil
}

type toolchainStreams struct {
	mutex          sync.Mutex
	stdout, stderr io.Writer
	failure        error
}

type toolchainWriter struct {
	streams    *toolchainStreams
	diagnostic bool
}

func (writer toolchainWriter) Write(data []byte) (int, error) {
	streams := writer.streams
	streams.mutex.Lock()
	defer streams.mutex.Unlock()
	destination := streams.stdout
	if writer.diagnostic {
		destination = streams.stderr
	}
	n, err := destination.Write(data)
	if err == nil && n != len(data) {
		err = io.ErrShortWrite
	}
	if streams.failure == nil {
		streams.failure = err
	}
	return n, err
}

func (streams *toolchainStreams) error() error {
	streams.mutex.Lock()
	defer streams.mutex.Unlock()
	return streams.failure
}

// A private typed signal cannot be forged by panic("os.Exit(7)"). The latched
// request also survives an interpreted recover. Cancellation stops subsequent
// interpreter frames. Panic unwinding can run defers: process-level os.Exit
// semantics and forced termination belong to the isolated worker adapter.
type toolchainExitSignal struct{ code int }

type toolchainExitState struct {
	mutex  sync.Mutex
	code   int
	exited bool
	cancel context.CancelFunc
}

func (exit *toolchainExitState) request(code int) {
	if code < 0 || code > 255 {
		panic(fmt.Errorf("os.Exit code must be between 0 and 255"))
	}
	exit.mutex.Lock()
	if !exit.exited {
		exit.code, exit.exited = code, true
	}
	exit.mutex.Unlock()
	exit.cancel()
	panic(toolchainExitSignal{code: code})
}

func (exit *toolchainExitState) result() (int, bool) {
	exit.mutex.Lock()
	defer exit.mutex.Unlock()
	return exit.code, exit.exited
}

// This source view rejects symlinks at every path component, including the
// project root. Recheck identity after opening to reject path replacement seen
// during source loading. This is source confinement, not an OS sandbox or a
// claim that pathname checks defeat an adversarial concurrent filesystem writer.
// The caller must supply a session-owned project whose paths it keeps stable.
type toolchainSourceFS struct{ root string }

func (source toolchainSourceFS) Open(name string) (fs.File, error) {
	if !fs.ValidPath(name) || strings.ContainsAny(name, "\\:") {
		return nil, &fs.PathError{Op: "open", Path: name, Err: fs.ErrInvalid}
	}
	filename := filepath.Join(source.root, filepath.FromSlash(name))
	before, err := toolchainPathInfo(filename)
	if err != nil {
		return nil, err
	}
	if !before.IsDir() && !before.Mode().IsRegular() {
		return nil, &fs.PathError{Op: "open", Path: name, Err: fs.ErrPermission}
	}
	file, err := os.Open(filename)
	if err != nil {
		return nil, err
	}
	after, err := file.Stat()
	if err == nil && !os.SameFile(before, after) {
		err = fmt.Errorf("source changed while opening %s", name)
	}
	if err == nil {
		var current fs.FileInfo
		current, err = toolchainPathInfo(filename)
		if err == nil && !os.SameFile(after, current) {
			err = fmt.Errorf("source changed while opening %s", name)
		}
	}
	if err != nil {
		file.Close()
		return nil, err
	}
	return file, nil
}

func (source toolchainSourceFS) ReadDir(name string) ([]fs.DirEntry, error) {
	file, err := source.Open(name)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	directory, ok := file.(fs.ReadDirFile)
	if !ok {
		return nil, &fs.PathError{Op: "readdir", Path: name, Err: fs.ErrInvalid}
	}
	entries, err := directory.ReadDir(-1)
	if err != nil {
		return nil, err
	}
	for _, entry := range entries {
		info, err := entry.Info()
		if err != nil {
			return nil, err
		}
		if info.Mode()&os.ModeSymlink != 0 || (!info.IsDir() && !info.Mode().IsRegular()) {
			return nil, fmt.Errorf("source directory contains a link or special file: %s", entry.Name())
		}
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name() < entries[j].Name() })
	return entries, nil
}

func toolchainPathInfo(name string) (fs.FileInfo, error) {
	if name == "" || !filepath.IsAbs(name) || filepath.Clean(name) != name {
		return nil, fmt.Errorf("path must be clean and absolute: %q", name)
	}
	parent := filepath.Dir(name)
	if parent != name {
		info, err := toolchainPathInfo(parent)
		if err != nil {
			return nil, err
		}
		if !info.IsDir() {
			return nil, fmt.Errorf("path component is not a directory: %s", parent)
		}
	}
	info, err := os.Lstat(name)
	if err != nil {
		return nil, err
	}
	if info.Mode()&os.ModeSymlink != 0 {
		return nil, fmt.Errorf("path contains a symbolic link: %s", name)
	}
	return info, nil
}
