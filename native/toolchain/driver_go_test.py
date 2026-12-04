"""Hosted integration tests for the driver and the real Go c-shared runtime."""

import json
import os
from pathlib import Path
import platform
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


class RealGoDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["QFLI_TOOLCHAIN_DRIVER"]).resolve()
        cls.runtime = Path(os.environ["QFLI_TOOLCHAIN_GO_RUNTIME"]).resolve()
        cls.abi = {
            "x86_64": "x86_64",
            "AMD64": "x86_64",
            "aarch64": "arm64-v8a",
            "arm64": "arm64-v8a",
        }[platform.machine()]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="qfli-go-driver-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.native = self.root / "native"
        self.native.mkdir(mode=0o700)
        self.driver = self.native / "libqfli_toolchain.so"
        shutil.copy2(self.binary, self.driver)
        shutil.copy2(self.runtime, self.native / "libqfli_go_runtime.so")

        self.project = self.root / "project"
        self.project.mkdir(mode=0o700)
        self.write_project_file("main.go", "package main\nfunc main() {}\n")
        self.session = self.root / "session"
        self.session.mkdir(mode=0o700)
        self.output = self.session / "output"
        self.output.mkdir(mode=0o700)
        self.assets = self.root / "assets"
        self.assets.mkdir(mode=0o700)
        self.request = {
            "protocol": "qfli-toolchain/1",
            "sessionId": "0123456789abcdef0123456789abcdef",
            "action": "run",
            "language": "go",
            "projectRoot": str(self.project),
            "entry": "main.go",
            "outputDir": str(self.output),
            "assetsRoot": str(self.assets),
            "timeoutMs": 5000,
            "stdinPresent": True,
            "argv": ["space arg", 'quote"', "中文"],
            "lease": {
                "packageName": "com.azurekiln.qfli.go.toolchain",
                "longVersionCode": "1",
                "abi": self.abi,
                "manifestSha256": "a" * 64,
            },
        }
        self.request_file = self.session / "request.json"

    def write_project_file(self, relative, source):
        path = self.project / relative
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def write_request(self):
        self.request_file.write_text(json.dumps(self.request), encoding="utf-8")
        self.request_file.chmod(0o600)

    def launch(self, *, data=b""):
        self.write_request()
        return subprocess.run(
            [str(self.driver), "--qfli-request", str(self.request_file)],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.root,
            timeout=10,
        )

    def frames(self, result):
        self.assertEqual(result.stderr, b"")
        frames = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertGreaterEqual(len(frames), 2)
        self.assertEqual(frames[0]["event"], "accepted")
        self.assertEqual([item["seq"] for item in frames],
                         list(range(1, len(frames) + 1)))
        self.assertTrue(all(item["sessionId"] == self.request["sessionId"]
                            for item in frames))
        self.assertEqual(frames[-1]["exitCode"], result.returncode)
        self.assertIn(frames[-1]["event"], ("done", "error"))
        return frames

    @staticmethod
    def stream_text(frames, stream):
        return "".join(item["text"] for item in frames if item["event"] == stream)

    def test_real_runtime_streams_input_args_project_cwd_temp_and_raw_fds(self):
        self.write_project_file(
            "main.go",
            '''package main
import (
    "fmt"
    "io"
    "os"
)
func main() {
    input, err := io.ReadAll(os.Stdin)
    if err != nil { fmt.Fprintln(os.Stderr, "stdin-error", err); os.Exit(21) }
    fmt.Printf("stdin=%q\\n", input)
    fmt.Printf("argv=%q\\n", os.Args[1:])
    cwd, err := os.Getwd()
    if err != nil { fmt.Fprintln(os.Stderr, "cwd-error", err); os.Exit(22) }
    fmt.Printf("cwd=%s\\n", cwd)
    fmt.Printf("tmp=%s\\n", os.TempDir())
    temporary, err := os.CreateTemp("", "driver-")
    if err != nil { fmt.Fprintln(os.Stderr, "temp-error", err); os.Exit(23) }
    fmt.Printf("temp-file=%s\\n", temporary.Name())
    if _, err := temporary.WriteString("session-temp"); err != nil {
        fmt.Fprintln(os.Stderr, "temp-write-error", err)
        os.Exit(24)
    }
    if err := temporary.Close(); err != nil {
        fmt.Fprintln(os.Stderr, "temp-close-error", err)
        os.Exit(25)
    }
    rawStdout := os.NewFile(uintptr(1), "raw-stdout")
    rawStderr := os.NewFile(uintptr(2), "raw-stderr")
    if rawStdout == nil || rawStderr == nil { os.Exit(26) }
    if _, err := rawStdout.Write([]byte("raw-fd-stdout\\n")); err != nil { os.Exit(27) }
    fmt.Fprintln(os.Stderr, "wrapped-stderr")
    if _, err := rawStderr.Write([]byte("raw-fd-stderr\\n")); err != nil { os.Exit(28) }
}
''',
        )

        payload = b"finite\x00input"
        frames = self.frames(self.launch(data=payload))
        stdout = self.stream_text(frames, "stdout")
        stderr = self.stream_text(frames, "stderr")
        self.assertEqual(frames[-1]["event"], "done")
        self.assertEqual(frames[-1]["exitCode"], 0)
        self.assertIn(r'stdin="finite\x00input"' + "\n", stdout)
        self.assertIn(r'"space arg" "quote\"" "中文"', stdout)
        self.assertIn(f"cwd={self.project}\n", stdout)
        self.assertIn(f"tmp={self.output}\n", stdout)
        self.assertIn(f"temp-file={self.output}{os.sep}driver-", stdout)
        self.assertIn("raw-fd-stdout\n", stdout)
        self.assertIn("raw-fd-stderr\n", stderr)
        self.assertIn("wrapped-stderr\n", stderr)

    def test_real_os_exit_statuses_skip_deferred_functions(self):
        source = '''package main
import (
    "fmt"
    "os"
    "qfli-project/localpkg"
)
func init() { fmt.Print("main-init;") }
func main() {
    defer fmt.Print("main-defer;")
    fmt.Print("main-body:", localpkg.Value, ";")
    os.Exit(EXIT_CODE)
}
'''
        for code in (0, 7, 255):
            with self.subTest(code=code):
                self.write_project_file("go.mod", "module qfli-project\n\ngo 1.23\n")
                self.write_project_file("main.go", source.replace("EXIT_CODE", str(code)))
                self.write_project_file(
                    "localpkg/value.go",
                    '''package localpkg
import "fmt"
var Value = "import-value"
func init() { fmt.Print("import-init;") }
''',
                )
                result = self.launch()
                frames = self.frames(result)
                stdout = self.stream_text(frames, "stdout")
                self.assertEqual(result.returncode, code)
                self.assertEqual(frames[-1]["event"], "done")
                self.assertEqual(stdout, "import-init;main-init;main-body:import-value;")
                self.assertNotIn("main-defer", stdout)

        for code in (0, 7, 255):
            with self.subTest(initializer_exit_code=code):
                self.write_project_file(
                    "main.go",
                    '''package main
import (
    "fmt"
    _ "qfli-project/localpkg"
)
func init() { fmt.Print("main-init;") }
func main() { fmt.Print("main-body;") }
''',
                )
                self.write_project_file(
                    "localpkg/value.go",
                    f'''package localpkg
import (
    "fmt"
    "os"
)
func init() {{
    defer fmt.Print("import-init-defer;")
    fmt.Print("import-init-before-exit;")
    os.Exit({code})
}}
''',
                )
                result = self.launch()
                frames = self.frames(result)
                stdout = self.stream_text(frames, "stdout")
                self.assertEqual(result.returncode, code)
                self.assertEqual(frames[-1]["event"], "done")
                self.assertEqual(stdout, "import-init-before-exit;")
                self.assertNotIn("import-init-defer", stdout)
                self.assertNotIn("main-init", stdout)
                self.assertNotIn("main-body", stdout)

    def test_selected_entry_runs_sibling_and_local_import_then_rejects_excluded_entry(self):
        self.write_project_file("go.mod", "module qfli-project\n\ngo 1.23\n")
        self.request["entry"] = "src/main.go"
        self.write_project_file(
            "src/main.go",
            '''package main
import (
    "fmt"
    "qfli-project/src/localpkg"
)
func init() { fmt.Print("selected-init;") }
func main() { fmt.Println("selected", helper(), localpkg.Value()) }
''',
        )
        self.write_project_file(
            "src/main2.go",
            'package main\nimport "fmt"\nfunc main() { fmt.Print("wrong-entry") }\n',
        )
        self.write_project_file(
            "src/helper.go",
            'package main\nfunc helper() string { return "helper" }\n',
        )
        self.write_project_file(
            "src/localpkg/value.go",
            '''package localpkg
import "fmt"
func init() { fmt.Print("import-init;") }
func Value() string { return "imported" }
''',
        )

        selected = self.frames(self.launch())
        self.assertEqual(selected[-1]["event"], "done")
        self.assertEqual(
            self.stream_text(selected, "stdout"),
            "import-init;selected-init;selected helper imported\n",
        )
        self.assertEqual(self.stream_text(selected, "stderr"), "")

        self.write_project_file(
            "src/main.go",
            '''//go:build qfli_unavailable_integration_tag

package main
import _ "qfli-project/src/localpkg"
func main() {}
''',
        )
        (self.project / "src/main2.go").unlink()
        self.write_project_file(
            "src/helper.go",
            'package main\nimport _ "qfli-project/src/localpkg"\n',
        )
        self.write_project_file(
            "src/localpkg/value.go",
            '''package localpkg
import (
    "fmt"
    "os"
)
func init() { fmt.Print("excluded-import-initializer-ran"); os.Exit(0) }
''',
        )

        excluded = self.frames(self.launch())
        self.assertNotEqual(excluded[-1]["event"], "done")
        self.assertNotEqual(excluded[-1]["exitCode"], 0)
        self.assertNotIn("excluded-import-initializer-ran",
                         self.stream_text(excluded, "stdout"))
        self.assertIn("excluded", self.stream_text(excluded, "stderr").lower())

    def test_panic_is_an_evaluation_error_distinct_from_process_exit(self):
        self.write_project_file(
            "main.go",
            '''package main
import "fmt"
func main() {
    defer fmt.Print("panic-defer;")
    fmt.Print("panic-before;")
    panic("integration-panic")
}
''',
        )
        frames = self.frames(self.launch())
        self.assertEqual(frames[-1]["event"], "error")
        self.assertEqual(frames[-1]["code"], "run_failed")
        self.assertNotEqual(frames[-1]["exitCode"], 0)
        self.assertIn("panic-before;panic-defer;", self.stream_text(frames, "stdout"))
        self.assertIn("integration-panic", self.stream_text(frames, "stderr"))

    def test_parent_deadline_stops_a_spinning_worker(self):
        self.request["timeoutMs"] = 1000
        self.write_project_file(
            "main.go",
            'package main\nimport "fmt"\nfunc main() { fmt.Println("spin-ready"); for {} }\n',
        )
        frames = self.frames(self.launch())
        self.assertEqual(frames[-1]["event"], "error")
        self.assertEqual(frames[-1]["code"], "timeout")
        self.assertEqual(frames[-1]["exitCode"], 124)
        self.assertIn("spin-ready\n", self.stream_text(frames, "stdout"))

    def test_signal_cancellation_reaps_the_started_worker(self):
        self.request["timeoutMs"] = 10000
        self.write_project_file(
            "main.go",
            'package main\nimport "fmt"\nfunc main() { fmt.Println("cancel-ready"); for {} }\n',
        )
        self.write_request()
        process = subprocess.Popen(
            [str(self.driver), "--qfli-request", str(self.request_file)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.root,
            bufsize=0,
        )
        captured = bytearray()
        try:
            process.stdin.close()
            process.stdin = None
            deadline = time.monotonic() + 9
            line = bytearray()
            saw_worker_output = False
            while time.monotonic() < deadline:
                ready, _, _ = select.select(
                    [process.stdout], [], [], max(0, deadline - time.monotonic()))
                if not ready:
                    self.fail("the real Go worker did not start before the deadline")
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    self.fail("the driver exited before the worker output marker")
                captured.extend(chunk)
                line.extend(chunk)
                while b"\n" in line:
                    raw, _, rest = line.partition(b"\n")
                    line = bytearray(rest)
                    frame = json.loads(raw)
                    if (frame.get("event") == "stdout" and
                            "cancel-ready" in frame.get("text", "")):
                        saw_worker_output = True
                        break
                if saw_worker_output:
                    break
            self.assertTrue(saw_worker_output)
            process.send_signal(signal.SIGTERM)
            remaining, error = process.communicate(
                timeout=max(0.1, deadline - time.monotonic()))
            frames = self.frames(subprocess.CompletedProcess(
                process.args, process.returncode, bytes(captured) + remaining, error))
            self.assertEqual(process.returncode, 130)
            self.assertEqual(frames[-1]["event"], "error")
            self.assertEqual(frames[-1]["code"], "cancelled")
            self.assertIn("cancel-ready\n", self.stream_text(frames, "stdout"))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
            process.stdout.close()
            process.stderr.close()


if __name__ == "__main__":
    unittest.main()
