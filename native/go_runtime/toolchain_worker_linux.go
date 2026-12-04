//go:build linux || android

package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"syscall"

	"github.com/traefik/yaegi/interp"
)

func runToolchainWorker(config toolchainWorkerConfig) toolchainWorkerResult {
	relative, err := filepath.Rel(config.ProjectRoot, config.EntryPath)
	if err != nil {
		return toolchainWorkerResult{ExitCode: 2, Kind: "invalid_config"}
	}
	source, err := newAnchoredToolchainSource(config.ProjectFD, config.EntryFD, config.TemporaryFD, filepath.ToSlash(relative))
	if err != nil {
		fmt.Fprintln(os.Stderr, "Invalid worker source descriptors.")
		return toolchainWorkerResult{ExitCode: 2, Kind: "invalid_config"}
	}
	defer source.Close()
	input, err := io.ReadAll(io.LimitReader(os.Stdin, 1024*1024+1))
	if err != nil || len(input) > 1024*1024 {
		fmt.Fprintln(os.Stderr, "Invalid worker input.")
		return toolchainWorkerResult{ExitCode: 2, Kind: "invalid_config"}
	}
	result := runGoToolchain(context.Background(), config.ProjectRoot, config.EntryPath, toolchainRunOptions{
		Args: config.Argv, Stdin: input, Stdout: os.Stdout, Stderr: os.Stderr,
		Environment: os.Environ(), TemporaryDirectory: config.TemporaryDirectory,
		source: source, processExit: os.Exit,
		configure: func(interpreter *interp.Interpreter) error {
			return source.configureTemporary(interpreter, config.TemporaryDirectory)
		},
	})
	kind := "completed"
	if result.ExitCode != 0 {
		kind = "evaluation_error"
	}
	return toolchainWorkerResult{ExitCode: result.ExitCode, Kind: kind}
}

// Default temporary creations use the retained session directory. Relative
// paths and absolute paths outside this directory are not scratch destinations.
func (source *anchoredToolchainSource) openTemporaryDirectory(label, directory string) (*os.File, string, error) {
	if directory == "" {
		directory = label
	}
	if !filepath.IsAbs(directory) || filepath.Clean(directory) != directory {
		return nil, "", fmt.Errorf("temporary directory must be inside the session directory")
	}
	relative, err := filepath.Rel(label, directory)
	if err != nil || validToolchainSourceName(filepath.ToSlash(relative)) != nil {
		return nil, "", fmt.Errorf("temporary directory must be inside the session directory")
	}
	file, err := openToolchainAt(int(source.temporary.Fd()), ".", true)
	if err != nil {
		return nil, "", err
	}
	if relative != "." {
		for _, part := range strings.Split(filepath.ToSlash(relative), "/") {
			next, err := openToolchainAt(int(file.Fd()), part, true)
			file.Close()
			if err != nil {
				return nil, "", err
			}
			file = next
		}
	}
	return file, directory, nil
}

func (source *anchoredToolchainSource) makeTemporary(label, directory, pattern string, isDirectory bool) (*os.File, string, error) {
	if strings.ContainsAny(pattern, "/\\") || strings.ContainsRune(pattern, 0) {
		return nil, "", fmt.Errorf("temporary pattern contains a path separator")
	}
	parent, directory, err := source.openTemporaryDirectory(label, directory)
	if err != nil {
		return nil, "", err
	}
	defer parent.Close()
	prefix, suffix := pattern, ""
	if index := strings.LastIndex(pattern, "*"); index >= 0 {
		prefix, suffix = pattern[:index], pattern[index+1:]
	}
	for attempt := 0; attempt < 10; attempt++ {
		var random [16]byte
		if _, err := rand.Read(random[:]); err != nil {
			return nil, "", err
		}
		name := prefix + hex.EncodeToString(random[:]) + suffix
		fullPath := filepath.Join(directory, name)
		if isDirectory {
			err := syscall.Mkdirat(int(parent.Fd()), name, 0700)
			if err == syscall.EEXIST {
				continue
			}
			return nil, fullPath, err
		}
		fd, err := syscall.Openat(int(parent.Fd()), name, syscall.O_RDWR|syscall.O_CREAT|syscall.O_EXCL|syscall.O_CLOEXEC|syscall.O_NOFOLLOW, 0600)
		if err == syscall.EEXIST {
			continue
		}
		if err != nil {
			return nil, "", err
		}
		return os.NewFile(uintptr(fd), fullPath), fullPath, nil
	}
	return nil, "", fmt.Errorf("unable to create a unique session temporary path")
}

func (source *anchoredToolchainSource) configureTemporary(interpreter *interp.Interpreter, label string) error {
	create := func(directory, pattern string) (*os.File, error) {
		file, _, err := source.makeTemporary(label, directory, pattern, false)
		return file, err
	}
	mkdir := func(directory, pattern string) (string, error) {
		_, name, err := source.makeTemporary(label, directory, pattern, true)
		return name, err
	}
	return interpreter.Use(interp.Exports{
		"os/os": {"CreateTemp": reflect.ValueOf(create), "MkdirTemp": reflect.ValueOf(mkdir)},
		"io/ioutil/ioutil": {"TempFile": reflect.ValueOf(create), "TempDir": reflect.ValueOf(mkdir)},
	})
}
