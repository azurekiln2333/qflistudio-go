//go:build linux || android

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestToolchainWorkerProcessFixture(t *testing.T) {
	encoded := os.Getenv("QFLI_TEST_WORKER_CONFIG")
	if encoded == "" {
		return
	}
	// This fixture executes only in a hosted test subprocess. The production
	// C++ launcher writes the same returned receipt to its private control pipe.
	result := toolchainWorkerJSON([]byte(encoded))
	fmt.Fprint(os.Stderr, "\nWORKER_RECEIPT:", result)
	var receipt toolchainWorkerResult
	if err := json.Unmarshal([]byte(result), &receipt); err != nil {
		os.Exit(99)
	}
	os.Exit(receipt.ExitCode)
}

func runToolchainWorkerFixture(t *testing.T, project, entry, temporary string, args []string, input []byte) (int, string, string) {
	t.Helper()
	files := make([]*os.File, 0, 3)
	for _, name := range []string{project, entry, temporary} {
		file, err := os.Open(name)
		if err != nil {
			t.Fatal(err)
		}
		defer file.Close()
		files = append(files, file)
	}
	config := toolchainWorkerConfig{ProjectRoot: project, EntryPath: entry, TemporaryDirectory: temporary, Argv: args, ProjectFD: 3, EntryFD: 4, TemporaryFD: 5}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	command := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestToolchainWorkerProcessFixture$")
	command.Env = append(os.Environ(), "QFLI_TEST_WORKER_CONFIG="+string(workerConfigJSON(t, config)))
	command.ExtraFiles = files
	command.Stdin = bytes.NewReader(input)
	var stdout, stderr bytes.Buffer
	command.Stdout, command.Stderr = &stdout, &stderr
	err := command.Run()
	if ctx.Err() != nil {
		t.Fatalf("worker fixture exceeded deadline: %v", ctx.Err())
	}
	code := 0
	if err != nil {
		failure, ok := err.(*exec.ExitError)
		if !ok {
			t.Fatal(err)
		}
		code = failure.ExitCode()
	}
	return code, stdout.String(), stderr.String()
}

func TestToolchainWorkerTrueExitSkipsDefersInMainAndImportedInit(t *testing.T) {
	for _, location := range []string{"main", "import-init"} {
		for _, code := range []int{0, 7, 255} {
			t.Run(fmt.Sprintf("%s-%d", location, code), func(t *testing.T) {
				project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
				entry := filepath.Join(project, "main.go")
				if location == "main" {
					writeGoSource(t, entry, fmt.Sprintf("package main\nimport (\"fmt\"; \"os\")\nfunc main() { defer fmt.Print(\"DEFER\"); fmt.Print(\"before\"); os.Exit(%d); fmt.Print(\"after\") }\n", code))
				} else {
					library := filepath.Join(project, "localpkg")
					if err := os.Mkdir(library, 0700); err != nil {
						t.Fatal(err)
					}
					writeGoSource(t, entry, "package main\nimport _ \"qfli-project/localpkg\"\nfunc main() { println(\"after\") }\n")
					writeGoSource(t, filepath.Join(library, "library.go"), fmt.Sprintf("package localpkg\nimport (\"fmt\"; \"os\")\nfunc init() { defer fmt.Print(\"DEFER\"); fmt.Print(\"before\"); os.Exit(%d) }\n", code))
				}
				actual, stdout, stderr := runToolchainWorkerFixture(t, project, entry, temporary, []string{}, nil)
				if actual != code || stdout != "before" || stderr != "" {
					t.Fatalf("process exit semantics changed: code=%d stdout=%q stderr=%q", actual, stdout, stderr)
				}
			})
		}
	}
}

func TestToolchainWorkerExcludedEntryCannotExitFromImportedInitializer(t *testing.T) {
	project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
	library := filepath.Join(project, "localpkg")
	if err := os.Mkdir(library, 0700); err != nil {
		t.Fatal(err)
	}
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "//go:build qfli_missing_cross_app_tag\n\npackage main\nfunc main() {}\n")
	writeGoSource(t, filepath.Join(project, "helper.go"), "package main\nimport _ \"qfli-project/localpkg\"\n")
	writeGoSource(t, filepath.Join(library, "library.go"), "package localpkg\nimport (\"fmt\"; \"os\")\nfunc init() { fmt.Print(\"SIDE EFFECT\"); os.Exit(0) }\n")
	code, stdout, stderr := runToolchainWorkerFixture(t, project, entry, temporary, []string{}, nil)
	if code != 1 || stdout != "" || !strings.Contains(stderr, "excluded") || !strings.Contains(stderr, `"kind":"evaluation_error"`) {
		t.Fatalf("excluded entry reached initializer: code=%d stdout=%q stderr=%q", code, stdout, stderr)
	}
}

func TestToolchainWorkerFiniteInputRawOutputAndCompletionReceipt(t *testing.T) {
	project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, `package main
import ("fmt"; "io"; "os")
func main() {
  input, err := io.ReadAll(os.Stdin); if err != nil { panic(err) }
  fmt.Printf("%s|%s|", input, os.Args[1])
  rawOut := os.NewFile(1, "raw-out"); if _, err := rawOut.WriteString("raw-out"); err != nil { panic(err) }
  rawErr := os.NewFile(2, "raw-err"); if _, err := rawErr.WriteString("raw-err"); err != nil { panic(err) }
  file, err := os.CreateTemp("", "worker-"); if err != nil { panic(err) }; file.Close()
}`)
	code, stdout, stderr := runToolchainWorkerFixture(t, project, entry, temporary, []string{"arg"}, []byte("input"))
	if code != 0 || stdout != "input|arg|raw-out" || stderr != "raw-err\nWORKER_RECEIPT:{\"exitCode\":0,\"kind\":\"completed\"}" {
		t.Fatalf("worker streams or receipt changed: code=%d stdout=%q stderr=%q", code, stdout, stderr)
	}
	entries, err := os.ReadDir(temporary)
	if err != nil || len(entries) != 1 || !strings.HasPrefix(entries[0].Name(), "worker-") {
		t.Fatalf("temporary file was not in session: %v %v", entries, err)
	}
}

func TestToolchainWorkerPanicTextIsEvaluationFailure(t *testing.T) {
	project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nfunc main() { panic(\"os.Exit(7)\") }\n")
	code, stdout, stderr := runToolchainWorkerFixture(t, project, entry, temporary, []string{}, nil)
	if code != 1 || stdout != "" || !strings.Contains(stderr, "os.Exit(7)") || !strings.Contains(stderr, `"kind":"evaluation_error"`) {
		t.Fatalf("panic text spoofed process exit: code=%d stdout=%q stderr=%q", code, stdout, stderr)
	}
}
