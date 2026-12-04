//go:build linux || android

package main

import (
	"fmt"
	"io"
	"io/fs"
	"os"
	"sort"
	"strings"
	"syscall"
	"unicode/utf8"
)

// anchoredToolchainSource owns duplicated parser descriptors. Every source path
// is opened relative to the project descriptor, never to a re-resolved label.
// Retaining an open directory prevents a concurrent rename from redirecting
// subsequent component opens into an attacker's replacement path.
type anchoredToolchainSource struct {
	project   *os.File
	entry     *os.File
	temporary *os.File
	entryName string
}

func newAnchoredToolchainSource(projectFD, entryFD, temporaryFD int, entryName string) (*anchoredToolchainSource, error) {
	if err := validToolchainSourceName(entryName); err != nil || entryName == "." {
		return nil, fmt.Errorf("invalid selected source path")
	}
	source := &anchoredToolchainSource{entryName: entryName}
	var err error
	for _, item := range []struct {
		fd        int
		name      string
		directory bool
		target    **os.File
	}{
		{projectFD, "project", true, &source.project},
		{entryFD, "entry", false, &source.entry},
		{temporaryFD, "temporary", true, &source.temporary},
	} {
		*item.target, err = duplicateToolchainFD(item.fd, item.name, item.directory)
		if err != nil {
			source.Close()
			return nil, err
		}
	}
	// Bind the selected descriptor to the currently rooted, no-follow path.
	file, err := source.Open(entryName)
	if err != nil {
		source.Close()
		return nil, err
	}
	file.Close()
	return source, nil
}

func duplicateToolchainFD(fd int, name string, directory bool) (*os.File, error) {
	if fd < 3 {
		return nil, fmt.Errorf("invalid %s descriptor", name)
	}
	ownedFD, err := syscall.Dup(fd)
	if err != nil {
		return nil, fmt.Errorf("duplicate %s descriptor: %w", name, err)
	}
	syscall.CloseOnExec(ownedFD)
	file := os.NewFile(uintptr(ownedFD), name)
	info, err := file.Stat()
	if err == nil && ((directory && !info.IsDir()) || (!directory && !info.Mode().IsRegular())) {
		err = fmt.Errorf("invalid %s descriptor type", name)
	}
	if err != nil {
		file.Close()
		return nil, err
	}
	return file, nil
}

func (source *anchoredToolchainSource) Close() error {
	var first error
	for _, file := range []*os.File{source.entry, source.temporary, source.project} {
		if file != nil {
			if err := file.Close(); err != nil && first == nil {
				first = err
			}
		}
	}
	return first
}

func validToolchainSourceName(name string) error {
	if !fs.ValidPath(name) || !utf8.ValidString(name) || len(name) > 240 || strings.Count(name, "/") >= 64 || strings.ContainsAny(name, "\\:") {
		return &fs.PathError{Op: "open", Path: name, Err: fs.ErrInvalid}
	}
	for _, character := range name {
		if character < 32 || character == 127 {
			return &fs.PathError{Op: "open", Path: name, Err: fs.ErrInvalid}
		}
	}
	return nil
}

func openToolchainAt(directory int, name string, requireDirectory bool) (*os.File, error) {
	flags := syscall.O_RDONLY | syscall.O_CLOEXEC | syscall.O_NOFOLLOW | syscall.O_NONBLOCK
	if requireDirectory {
		flags |= syscall.O_DIRECTORY
	}
	fd, err := syscall.Openat(directory, name, flags, 0)
	if err != nil {
		return nil, &fs.PathError{Op: "openat", Path: name, Err: err}
	}
	file := os.NewFile(uintptr(fd), name)
	info, err := file.Stat()
	if err == nil && !info.IsDir() && !info.Mode().IsRegular() {
		err = &fs.PathError{Op: "openat", Path: name, Err: fs.ErrPermission}
	}
	if err != nil {
		file.Close()
		return nil, err
	}
	return file, nil
}

func (source *anchoredToolchainSource) Open(name string) (fs.File, error) {
	if err := validToolchainSourceName(name); err != nil {
		return nil, err
	}
	// Opening '.' creates an independent directory cursor; dup would share its
	// offset with the parser and parallel directory readers.
	file, err := openToolchainAt(int(source.project.Fd()), ".", true)
	if err != nil {
		return nil, err
	}
	if name == "." {
		return file, nil
	}
	components := strings.Split(name, "/")
	for index, component := range components {
		next, err := openToolchainAt(int(file.Fd()), component, index < len(components)-1)
		file.Close()
		if err != nil {
			return nil, err
		}
		file = next
	}
	if name == source.entryName {
		selected, err := source.entry.Stat()
		if err != nil {
			file.Close()
			return nil, err
		}
		opened, err := file.Stat()
		if err != nil || !os.SameFile(selected, opened) {
			file.Close()
			return nil, fmt.Errorf("selected source descriptor no longer matches project entry")
		}
	}
	return file, nil
}

func (source *anchoredToolchainSource) ReadFile(name string) ([]byte, error) {
	file, err := source.Open(name)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil {
		return nil, err
	}
	const maximum = 32 * 1024 * 1024
	if !info.Mode().IsRegular() || info.Size() > maximum {
		return nil, fmt.Errorf("source is not a bounded regular file")
	}
	data, err := io.ReadAll(io.LimitReader(file, maximum+1))
	if err == nil && len(data) > maximum {
		err = fmt.Errorf("source exceeds 32 MiB")
	}
	if err != nil {
		return nil, err
	}
	return data, nil
}

type anchoredToolchainDirEntry struct{ info fs.FileInfo }

func (entry anchoredToolchainDirEntry) Name() string              { return entry.info.Name() }
func (entry anchoredToolchainDirEntry) IsDir() bool               { return entry.info.IsDir() }
func (entry anchoredToolchainDirEntry) Type() fs.FileMode         { return entry.info.Mode().Type() }
func (entry anchoredToolchainDirEntry) Info() (fs.FileInfo, error) { return entry.info, nil }

func (source *anchoredToolchainSource) ReadDir(name string) ([]fs.DirEntry, error) {
	opened, err := source.Open(name)
	if err != nil {
		return nil, err
	}
	defer opened.Close()
	file := opened.(*os.File)
	names, err := file.Readdirnames(4097)
	if err != nil && err != io.EOF {
		return nil, err
	}
	if len(names) > 4096 {
		return nil, fmt.Errorf("source directory exceeds 4096 entries")
	}
	entries := make([]fs.DirEntry, 0, len(names))
	for _, name := range names {
		// Do not call os.DirEntry.Info: implementations can stat its pathname.
		// Open each child from the still-open directory and inspect that handle.
		child, err := openToolchainAt(int(file.Fd()), name, false)
		if err != nil {
			return nil, err
		}
		info, err := child.Stat()
		child.Close()
		if err != nil {
			return nil, err
		}
		entries = append(entries, anchoredToolchainDirEntry{info: info})
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name() < entries[j].Name() })
	return entries, nil
}
