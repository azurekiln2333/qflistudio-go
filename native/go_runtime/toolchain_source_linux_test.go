//go:build linux || android

package main

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func anchoredSourceFixture(t *testing.T) (*anchoredToolchainSource, string) {
	t.Helper()
	project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
	writeGoSource(t, filepath.Join(project, "main.go"), "package main\nfunc main() {}\n")
	files := make([]*os.File, 0, 3)
	for _, name := range []string{project, filepath.Join(project, "main.go"), temporary} {
		file, err := os.Open(name)
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, file)
		t.Cleanup(func() { file.Close() })
	}
	source, err := newAnchoredToolchainSource(int(files[0].Fd()), int(files[1].Fd()), int(files[2].Fd()), "main.go")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { source.Close() })
	// The source owns duplicates; the parser's handles can be closed separately.
	for _, file := range files {
		if err := file.Close(); err != nil {
			t.Fatal(err)
		}
	}
	return source, project
}

func TestAnchoredToolchainSourceKeepsRootAfterRename(t *testing.T) {
	source, project := anchoredSourceFixture(t)
	parent := toolchainTestDirectory(t)
	moved := filepath.Join(parent, "original")
	if err := os.Rename(project, moved); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(project, 0700); err != nil {
		t.Fatal(err)
	}
	writeGoSource(t, filepath.Join(project, "main.go"), "replacement")
	data, err := fs.ReadFile(source, "main.go")
	if err != nil || string(data) != "package main\nfunc main() {}\n" {
		t.Fatalf("read escaped retained root: %q %v", data, err)
	}
}

func TestAnchoredToolchainSourceRejectsReplacedEntry(t *testing.T) {
	source, project := anchoredSourceFixture(t)
	entry := filepath.Join(project, "main.go")
	if err := os.Rename(entry, filepath.Join(project, "old.go")); err != nil {
		t.Fatal(err)
	}
	writeGoSource(t, entry, "replacement")
	if _, err := fs.ReadFile(source, "main.go"); err == nil || !strings.Contains(err.Error(), "descriptor") {
		t.Fatalf("replacement selected source was accepted: %v", err)
	}
}

func TestAnchoredToolchainSourceRejectsLinksAtEveryComponent(t *testing.T) {
	for _, mode := range []string{"file", "directory"} {
		t.Run(mode, func(t *testing.T) {
			source, project := anchoredSourceFixture(t)
			external := toolchainTestDirectory(t)
			writeGoSource(t, filepath.Join(external, "outside.go"), "outside")
			var relative string
			if mode == "file" {
				relative = "linked.go"
				if err := os.Symlink(filepath.Join(external, "outside.go"), filepath.Join(project, relative)); err != nil {
					t.Fatal(err)
				}
			} else {
				relative = "linked/outside.go"
				if err := os.Symlink(external, filepath.Join(project, "linked")); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := fs.ReadFile(source, relative); err == nil {
				t.Fatal("source followed a symbolic link")
			}
			if _, err := fs.ReadDir(source, "."); err == nil {
				t.Fatal("directory enumeration accepted a symbolic link")
			}
		})
	}
}

func TestAnchoredToolchainDirectoryReadsHaveIndependentOffsets(t *testing.T) {
	source, project := anchoredSourceFixture(t)
	writeGoSource(t, filepath.Join(project, "helper.go"), "package main\n")
	for index := 0; index < 3; index++ {
		entries, err := fs.ReadDir(source, ".")
		if err != nil || len(entries) != 2 || entries[0].Name() != "helper.go" || entries[1].Name() != "main.go" {
			t.Fatalf("directory cursor was reused: %v %v", entries, err)
		}
	}
}

func TestAnchoredToolchainSourceRejectsWrongEntryHandleAndDescriptorTypes(t *testing.T) {
	project := toolchainTestDirectory(t)
	writeGoSource(t, filepath.Join(project, "main.go"), "package main\nfunc main() {}\n")
	writeGoSource(t, filepath.Join(project, "other.go"), "package main\n")
	root, err := os.Open(project)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	other, err := os.Open(filepath.Join(project, "other.go"))
	if err != nil {
		t.Fatal(err)
	}
	defer other.Close()
	for _, fds := range [][3]int{
		{int(root.Fd()), int(other.Fd()), int(root.Fd())},
		{int(other.Fd()), int(other.Fd()), int(root.Fd())},
		{int(root.Fd()), int(root.Fd()), int(root.Fd())},
		{int(root.Fd()), int(other.Fd()), int(other.Fd())},
		{0, int(other.Fd()), int(root.Fd())},
	} {
		if source, err := newAnchoredToolchainSource(fds[0], fds[1], fds[2], "main.go"); err == nil {
			source.Close()
			t.Fatalf("invalid descriptor binding accepted: %v", fds)
		}
		if _, err := root.Stat(); err != nil {
			t.Fatalf("constructor closed borrowed root: %v", err)
		}
		if _, err := other.Stat(); err != nil {
			t.Fatalf("constructor closed borrowed entry: %v", err)
		}
	}
}

func TestAnchoredToolchainSourceRejectsInvalidNames(t *testing.T) {
	source, _ := anchoredSourceFixture(t)
	for _, name := range []string{"../main.go", "a/../main.go", "/main.go", "a\\main.go", "a:main.go", "bad\n.go", strings.Repeat("a", 241), strings.Repeat("a/", 64) + "main.go"} {
		if opened, err := source.Open(name); err == nil {
			opened.Close()
			t.Fatalf("unsafe name accepted: %q", name)
		}
	}
}

type failedToolchainSiblingFS struct{ fs.FS }

func (source failedToolchainSiblingFS) ReadFile(name string) ([]byte, error) {
	if name == "helper.go" {
		return nil, fs.ErrPermission
	}
	return fs.ReadFile(source.FS, name)
}

func TestToolchainSiblingReadErrorsFailClosed(t *testing.T) {
	project := toolchainTestDirectory(t)
	writeGoSource(t, filepath.Join(project, "main.go"), "package main\nfunc main() {}\n")
	writeGoSource(t, filepath.Join(project, "helper.go"), "package main\n")
	source := failedToolchainSiblingFS{FS: os.DirFS(project)}
	if _, err := competingMainFilesFromFS(source, ".", project, "main.go", true); err == nil {
		t.Fatal("cross-app sibling read error was discarded")
	}
	if _, err := competingMainFilesFromFS(source, ".", project, "main.go", false); err != nil {
		t.Fatalf("standalone discovery semantics changed: %v", err)
	}
}
