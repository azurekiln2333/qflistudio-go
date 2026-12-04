package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func toolchainTestDirectory(t *testing.T) string {
	t.Helper()
	// macOS's system temporary directory can contain a /var symlink. The
	// adapter receives canonical directories from the session owner.
	directory, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	return directory
}

func toolchainTestRun(t *testing.T, project, entry string, options toolchainRunOptions) (runResult, string, string) {
	t.Helper()
	var stdout, stderr outputBuffer
	options.Stdout, options.Stderr = &stdout, &stderr
	if options.TemporaryDirectory == "" {
		options.TemporaryDirectory = toolchainTestDirectory(t)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	result := runGoToolchain(ctx, project, entry, options)
	if result.Stdout != "" || result.Stderr != "" {
		t.Fatalf("cross-app output must use the supplied writers: %+v", result)
	}
	return result, stdout.String(), stderr.String()
}

func TestToolchainFiniteInputArgsAndSessionEnvironment(t *testing.T) {
	project, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t)
	nested := filepath.Join(project, "nested")
	if err := os.Mkdir(nested, 0700); err != nil {
		t.Fatal(err)
	}
	entry := filepath.Join(nested, "main.go")
	writeGoSource(t, entry, `package main
import ("fmt"; "io"; "os"; "path/filepath")
func main() {
  data, err := io.ReadAll(os.Stdin); if err != nil { panic(err) }
  next := make([]byte, 1); n, err := os.Stdin.Read(next)
  eof := n == 0 && err == io.EOF
  cwd, _ := os.Getwd()
  file, err := os.CreateTemp("", "cross-app-"); if err != nil { panic(err) }
  defer file.Close()
  fmt.Printf("%q|%q|%t|%t|%t|%t|%t|%s", string(data), os.Args[1:], eof, cwd == os.Getenv("EXPECTED_ROOT"), filepath.Dir(file.Name()) == os.TempDir(), os.TempDir() == os.Getenv("TMPDIR"), os.Args[0] == os.Getenv("EXPECTED_ENTRY"), os.Getenv("SESSION_VALUE"))
  fmt.Fprint(os.Stderr, "diagnostic")
  os.Setenv("SESSION_VALUE", "interpreted")
}`)
	beforeCwd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	beforeTemp, beforeSession := os.Getenv("TMPDIR"), os.Getenv("SESSION_VALUE")
	result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{
		Stdin: []byte("hello\x00世界\n"), Args: []string{"one two", "三", ""},
		TemporaryDirectory: temporary,
		Environment: []string{"EXPECTED_ROOT=" + project, "EXPECTED_ENTRY=" + entry, "SESSION_VALUE=local", "TMPDIR=ignored"},
	})
	want := fmt.Sprintf("%q|%q|true|true|true|true|true|local", "hello\x00世界\n", []string{"one two", "三", ""})
	if result.ExitCode != 0 || stdout != want || stderr != "diagnostic" {
		t.Fatalf("unexpected execution: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
	afterCwd, err := os.Getwd()
	if err != nil || afterCwd != beforeCwd || os.Getenv("TMPDIR") != beforeTemp || os.Getenv("SESSION_VALUE") != beforeSession {
		t.Fatalf("host cwd/environment changed: cwd=%q err=%v", afterCwd, err)
	}
	if _, err := os.Stat(filepath.Join(project, ".qfli")); !os.IsNotExist(err) {
		t.Fatalf("cross-app execution created standalone temp storage: %v", err)
	}
}

func TestToolchainPreservesSelectedEntryHelpersImportsAndConstraints(t *testing.T) {
	project := toolchainTestDirectory(t)
	nested, imported := filepath.Join(project, "nested"), filepath.Join(project, "localpkg")
	for _, directory := range []string{nested, imported} {
		if err := os.Mkdir(directory, 0700); err != nil {
			t.Fatal(err)
		}
	}
	entry := filepath.Join(nested, "chosen.go")
	writeGoSource(t, entry, "package main\nimport (\"fmt\"; \"qfli-project/localpkg\")\nfunc main() { fmt.Println(helper(), localpkg.Value()) }\n")
	writeGoSource(t, filepath.Join(nested, "other.go"), "package main\nfunc main() { unfinished\n")
	writeGoSource(t, filepath.Join(nested, "helper.go"), "package main\nfunc helper() string { return \"selected\" }\n")
	writeGoSource(t, filepath.Join(nested, "excluded.go"), "//go:build qfli_missing_cross_app_tag\n\npackage main\nfunc helper() string { return \"wrong\" }\n")
	writeGoSource(t, filepath.Join(imported, "value.go"), "package localpkg\nfunc Value() string { return \"imported\" }\n")
	result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
	if result.ExitCode != 0 || stdout != "selected imported\n" || stderr != "" {
		t.Fatalf("entry view changed: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
	writeGoSource(t, entry, "//go:build qfli_missing_cross_app_tag\n\npackage main\nfunc main() {}\n")
	result, stdout, stderr = toolchainTestRun(t, project, entry, toolchainRunOptions{})
	if result.ExitCode != 1 || stdout != "" || !strings.Contains(stderr, "excluded") {
		t.Fatalf("excluded selected entry was accepted: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
}

func TestToolchainExitStatusIsTypedAndStandaloneExitIsUnchanged(t *testing.T) {
	for _, code := range []int{0, 7, 255} {
		t.Run(fmt.Sprint(code), func(t *testing.T) {
			project := toolchainTestDirectory(t)
			entry := filepath.Join(project, "main.go")
			writeGoSource(t, entry, fmt.Sprintf("package main\nimport (\"fmt\"; \"os\")\nfunc main() { fmt.Print(\"before\"); os.Exit(%d); fmt.Print(\"after\") }\n", code))
			result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
			if result.ExitCode != code || stdout != "before" || stderr != "" {
				t.Fatalf("real exit was lost: %+v stdout=%q stderr=%q", result, stdout, stderr)
			}
			standalone := runGo(project, entry)
			if standalone.ExitCode != 1 || !strings.Contains(standalone.Stderr, fmt.Sprintf("os.Exit(%d)", code)) {
				t.Fatalf("standalone restricted exit changed: %+v", standalone)
			}
		})
	}
	for _, source := range []string{
		"package main\nfunc main() { panic(\"os.Exit(7)\") }\n",
		"package main\nimport \"os\"\nfunc main() { os.Exit(256) }\n",
		"package main\nimport \"os\"\nfunc main() { os.Exit(-1) }\n",
	} {
		project := toolchainTestDirectory(t)
		entry := filepath.Join(project, "main.go")
		writeGoSource(t, entry, source)
		result, _, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
		if result.ExitCode != 1 || stderr == "" {
			t.Fatalf("panic/invalid exit was not a failure: %+v stderr=%q", result, stderr)
		}
	}
}

func TestToolchainExitFromWorkerAndRecoveredPanicKeepsRequestedStatus(t *testing.T) {
	for _, body := range []string{
		"go os.Exit(7); select {}",
		"defer func() { recover() }(); os.Exit(7)",
	} {
		project := toolchainTestDirectory(t)
		entry := filepath.Join(project, "main.go")
		writeGoSource(t, entry, "package main\nimport \"os\"\nfunc main() { "+body+" }\n")
		result, _, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
		if result.ExitCode != 7 || stderr != "" {
			t.Fatalf("exit request was lost: %+v stderr=%q", result, stderr)
		}
	}
}

func TestToolchainInitExitCannotAcceptExcludedSelectedEntry(t *testing.T) {
	otherOS := "windows"
	if runtime.GOOS == otherOS {
		otherOS = "linux"
	}
	for _, test := range []struct {
		name   string
		prefix string
	}{
		{name: "selected.go", prefix: "//go:build qfli_missing_cross_app_tag\n\n"},
		{name: "_selected.go"},
		{name: "selected_" + otherOS + ".go"},
	} {
		t.Run(test.name, func(t *testing.T) {
			project := toolchainTestDirectory(t)
			entry := filepath.Join(project, test.name)
			writeGoSource(t, entry, test.prefix+"package main\nimport \"fmt\"\nfunc main() { fmt.Print(\"main\") }\n")
			writeGoSource(t, filepath.Join(project, "helper.go"), "package main\nimport (\"fmt\"; \"os\")\nfunc init() { fmt.Println(\"init\"); os.Exit(0) }\n")
			result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
			if result.ExitCode != 1 || stdout != "" || !strings.Contains(stderr, "excluded") {
				t.Fatalf("initializer accepted an excluded entry: %+v stdout=%q stderr=%q", result, stdout, stderr)
			}
		})
	}
}

func TestToolchainValidEntryInitExitDoesNotRunInitializationTwice(t *testing.T) {
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nimport \"fmt\"\nfunc main() { fmt.Println(\"main\") }\n")
	writeGoSource(t, filepath.Join(project, "helper.go"), "package main\nimport (\"fmt\"; \"os\")\nfunc init() { fmt.Println(\"init\"); os.Exit(0) }\n")
	result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
	if result.ExitCode != 0 || stdout != "init\n" || stderr != "" {
		t.Fatalf("initializer was repeated or valid exit was rejected: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
}

func TestToolchainPreparesImportedInitializersBeforeExecution(t *testing.T) {
	for _, mode := range []string{"normal", "exit", "excluded", "invalid"} {
		t.Run(mode, func(t *testing.T) {
			project := toolchainTestDirectory(t)
			library := filepath.Join(project, "localpkg")
			if err := os.Mkdir(library, 0700); err != nil {
				t.Fatal(err)
			}
			entry := filepath.Join(project, "main.go")
			mainSource := "package main\nimport (\"fmt\"; \"qfli-project/localpkg\")\nfunc init() { fmt.Print(\"entry-init;\") }\nfunc main() { fmt.Print(localpkg.Value) }\n"
			if mode == "excluded" {
				mainSource = "//go:build qfli_missing_cross_app_tag\n\n" + mainSource
				// Import remains active despite the selected source exclusion.
				writeGoSource(t, filepath.Join(project, "helper.go"), "package main\nimport _ \"qfli-project/localpkg\"\n")
			} else if mode == "invalid" {
				mainSource = strings.Replace(mainSource, "fmt.Print(localpkg.Value)", "fmt.Print(localpkg.Value, undefined)", 1)
			}
			writeGoSource(t, entry, mainSource)
			librarySource := "package localpkg\nimport \"fmt\"\nvar Value = value()\nfunc value() string { fmt.Print(\"global;\"); return \"main\" }\nfunc init() { fmt.Print(\"import-init;\") }\n"
			if mode == "exit" {
				librarySource = "package localpkg\nimport (\"fmt\"; \"os\")\nvar Value = \"main\"\nfunc init() { fmt.Print(\"import-init;\"); os.Exit(7) }\n"
			}
			writeGoSource(t, filepath.Join(library, "library.go"), librarySource)
			result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
			switch mode {
			case "normal":
				if result.ExitCode != 0 || stdout != "global;import-init;entry-init;main" || stderr != "" {
					t.Fatalf("initialization order/count changed: %+v stdout=%q stderr=%q", result, stdout, stderr)
				}
			case "exit":
				if result.ExitCode != 7 || stdout != "import-init;" || stderr != "" {
					t.Fatalf("imported initializer exit was lost: %+v stdout=%q stderr=%q", result, stdout, stderr)
				}
			default:
				if result.ExitCode != 1 || stdout != "" || stderr == "" {
					t.Fatalf("invalid entry executed initializers: %+v stdout=%q stderr=%q", result, stdout, stderr)
				}
			}
		})
	}
}

type toolchainNotifyingWriter struct {
	output outputBuffer
	wrote  chan struct{}
}

func (writer *toolchainNotifyingWriter) Write(data []byte) (int, error) {
	n, err := writer.output.Write(data)
	select {
	case writer.wrote <- struct{}{}:
	default:
	}
	return n, err
}

func TestToolchainStreamsBeforeCompletionAndCancels(t *testing.T) {
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nimport \"fmt\"\nfunc main() { fmt.Print(\"live\"); select {} }\n")
	writer := &toolchainNotifyingWriter{wrote: make(chan struct{}, 1)}
	var stderr outputBuffer
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	options := toolchainRunOptions{Stdout: writer, Stderr: &stderr, TemporaryDirectory: toolchainTestDirectory(t)}
	done := make(chan runResult, 1)
	go func() { done <- runGoToolchain(ctx, project, entry, options) }()
	select {
	case <-writer.wrote:
		cancel()
	case <-ctx.Done():
		t.Fatal("output did not arrive while the program was running")
	}
	select {
	case result := <-done:
		if result.ExitCode != 1 || writer.output.String() != "live" || !strings.Contains(stderr.String(), "canceled") {
			t.Fatalf("unexpected cancellation: %+v stdout=%q stderr=%q", result, writer.output.String(), stderr.String())
		}
	case <-time.After(5 * time.Second):
		t.Fatal("interpreted channel wait did not stop")
	}
}

func TestToolchainRejectsInputLimitsBeforeExecution(t *testing.T) {
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nfunc main() { println(\"ran\") }\n")
	cases := []toolchainRunOptions{
		{Args: make([]string, 65)},
		{Args: []string{strings.Repeat("x", 4097)}},
		{Args: []string{strings.Repeat("x", 4096), strings.Repeat("x", 4096), strings.Repeat("x", 4096), strings.Repeat("x", 4096), "x"}},
		{Args: []string{"nul\x00argument"}},
		{Args: []string{string([]byte{0xff})}},
		{Stdin: make([]byte, 1024*1024+1)},
	}
	for index, options := range cases {
		result, stdout, stderr := toolchainTestRun(t, project, entry, options)
		if result.ExitCode != 127 || stdout != "" || stderr == "" {
			t.Fatalf("case %d did not reject input: %+v stdout=%q stderr=%q", index, result, stdout, stderr)
		}
	}
}

func TestToolchainAcceptsExactInputLimitsAndNilInputEOF(t *testing.T) {
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, `package main
import ("fmt"; "io"; "os")
func main() {
  data, err := io.ReadAll(os.Stdin); if err != nil { panic(err) }
  total := 0; for _, arg := range os.Args[1:] { total += len(arg) }
  fmt.Printf("%d %d %d", len(data), len(os.Args)-1, total)
}`)
	args := make([]string, 64)
	for index := 0; index < 4; index++ {
		args[index] = strings.Repeat("x", 4096)
	}
	result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{
		Args: args, Stdin: make([]byte, 1024*1024),
	})
	if result.ExitCode != 0 || stdout != "1048576 64 16384" || stderr != "" {
		t.Fatalf("valid boundary rejected: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
	result, stdout, stderr = toolchainTestRun(t, project, entry, toolchainRunOptions{})
	if result.ExitCode != 0 || stdout != "0 0 0" || stderr != "" {
		t.Fatalf("nil input did not produce EOF: %+v stdout=%q stderr=%q", result, stdout, stderr)
	}
}

func TestStandaloneRetainsEntryDirectoryAndProjectTemporaryDirectory(t *testing.T) {
	project := toolchainTestDirectory(t)
	nested := filepath.Join(project, "nested")
	if err := os.Mkdir(nested, 0700); err != nil {
		t.Fatal(err)
	}
	entry := filepath.Join(nested, "main.go")
	writeGoSource(t, entry, `package main
import ("fmt"; "os"; "path/filepath")
func main() {
  cwd, _ := os.Getwd()
  fmt.Println(cwd == filepath.Dir(os.Args[0]), os.TempDir() == filepath.Join(filepath.Dir(cwd), ".qfli", "tmp"), len(os.Args))
}`)
	result := runGoWithContext(context.Background(), project, entry)
	if result.ExitCode != 0 || result.Stdout != "true true 1\n" || result.Stderr != "" {
		t.Fatalf("standalone defaults changed: %+v", result)
	}
}

func TestToolchainRejectsSourceSymlinks(t *testing.T) {
	for _, kind := range []string{"entry", "helper", "import-file", "import-directory", "project", "temporary"} {
		t.Run(kind, func(t *testing.T) {
			project, external, temporary := toolchainTestDirectory(t), toolchainTestDirectory(t), toolchainTestDirectory(t)
			entry := filepath.Join(project, "main.go")
			writeGoSource(t, entry, "package main\nimport \"fmt\"\nfunc main() { fmt.Print(\"ran\") }\n")
			target, link := filepath.Join(external, "outside.go"), filepath.Join(project, "linked.go")
			writeGoSource(t, target, "package main\nfunc main() {}\n")
			switch kind {
			case "entry":
				entry = link
			case "helper":
				writeGoSource(t, target, "package main\nfunc helper() {}\n")
			case "import-file", "import-directory":
				writeGoSource(t, entry, "package main\nimport (\"fmt\"; \"qfli-project/localpkg\")\nfunc main() { fmt.Print(localpkg.Value()) }\n")
				writeGoSource(t, target, "package localpkg\nfunc Value() string { return \"escaped\" }\n")
				if kind == "import-directory" {
					target, link = external, filepath.Join(project, "localpkg")
				} else {
					directory := filepath.Join(project, "localpkg")
					if err := os.Mkdir(directory, 0700); err != nil {
						t.Fatal(err)
					}
					link = filepath.Join(directory, "value.go")
				}
			case "project":
				target, link = project, filepath.Join(external, "project")
				project, entry = link, filepath.Join(link, "main.go")
			case "temporary":
				target, link = temporary, filepath.Join(external, "temporary")
				temporary = link
			}
			if err := os.Symlink(target, link); err != nil {
				t.Skipf("host does not permit symlink creation: %v", err)
			}
			result, stdout, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{TemporaryDirectory: temporary})
			if result.ExitCode == 0 || stdout != "" || stderr == "" {
				t.Fatalf("linked source was accepted: %+v stdout=%q stderr=%q", result, stdout, stderr)
			}
		})
	}
}

func TestToolchainSourceRejectsTraversalAndOutsideEntry(t *testing.T) {
	project := toolchainTestDirectory(t)
	source := toolchainSourceFS{root: project}
	for _, name := range []string{"../outside.go", "/outside.go", "a/../outside.go", "a\\..\\outside.go", "C:/outside.go"} {
		if file, err := source.Open(name); err == nil {
			file.Close()
			t.Fatalf("unsafe source path opened: %q", name)
		}
	}
	entry := filepath.Join(toolchainTestDirectory(t), "outside.go")
	writeGoSource(t, entry, "package main\nfunc main() {}\n")
	result, _, stderr := toolchainTestRun(t, project, entry, toolchainRunOptions{})
	if result.ExitCode != 127 || !strings.Contains(stderr, "outside") {
		t.Fatalf("outside entry accepted: %+v stderr=%q", result, stderr)
	}
}

type toolchainFailingWriter struct{}

func (toolchainFailingWriter) Write([]byte) (int, error) { return 0, io.ErrClosedPipe }

func TestToolchainOutputFailureCannotReportSuccess(t *testing.T) {
	project := toolchainTestDirectory(t)
	entry := filepath.Join(project, "main.go")
	writeGoSource(t, entry, "package main\nimport \"fmt\"\nfunc main() { fmt.Print(\"output\") }\n")
	var stderr outputBuffer
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	result := runGoToolchain(ctx, project, entry, toolchainRunOptions{
		Stdout: toolchainFailingWriter{}, Stderr: &stderr, TemporaryDirectory: toolchainTestDirectory(t),
	})
	if result.ExitCode != 1 {
		t.Fatalf("failed output was reported as success: %+v", result)
	}
}
