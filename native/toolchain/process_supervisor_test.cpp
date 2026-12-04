#include "process_supervisor.h"

#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <stdexcept>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace qfli::toolchain;
volatile std::sig_atomic_t cancellation = 0;
void markCancelled(int) { cancellation = 1; }
void require(bool condition, const char* message) {
  if (!condition) throw std::runtime_error(message);
}
void writeAll(int fd, std::string_view text) {
  while (!text.empty()) {
    const ssize_t size = write(fd, text.data(), text.size());
    if (size < 0 && errno == EINTR) continue;
    if (size <= 0) _exit(90);
    text.remove_prefix(static_cast<std::size_t>(size));
  }
}
class Input {
 public:
  explicit Input(std::string_view bytes) {
    char path[] = "/tmp/qfli-supervisor-input-XXXXXX";
    fd = mkstemp(path);
    require(fd >= 0, "create test input");
    unlink(path);
    writeAll(fd, bytes);
    require(lseek(fd, 0, SEEK_SET) == 0, "rewind test input");
  }
  ~Input() { close(fd); }
  int fd;
};
struct Capture {
  std::string wire;
  EventWriter writer{TrustedSession{
      "0123456789abcdef0123456789abcdef",
      TrustedLease{"com.azurekiln.qfli.go.toolchain", "1",
                   AndroidAbi::X86_64, std::string(64, 'a')}},
      EventLimits{}, [this](std::string_view frame) {
        wire.append(frame); return true;
      }};
  Capture() { require(writer.accept() == WriteResult::Ok, "accept request"); }
};
ProcessResult run(Input& input, Capture& capture, WorkerEntry entry,
                  void* context = nullptr, std::uint32_t timeout = 3000) {
  ProcessOptions options;
  options.inputFd = input.fd;
  options.stdinPresent = true;
  options.timeoutMs = timeout;
  options.cancelled = &cancellation;
  auto result = superviseProcess(options, entry, context, capture.writer);
  require(result.cleanupConfirmed, "cleanup confirmed");
  int status = 0;
  errno = 0;
  require(waitpid(-1, &status, WNOHANG) == -1 && errno == ECHILD,
          "no child or adopted descendant remains");
  return result;
}

WorkerCompletion echo(void*) {
  char bytes[257];
  for (;;) {
    const ssize_t size = read(0, bytes, sizeof(bytes));
    if (size < 0 && errno == EINTR) continue;
    if (size < 0) return {2, WorkerKind::EvaluationError};
    if (size == 0) break;
    writeAll(1, std::string_view(bytes, static_cast<std::size_t>(size)));
  }
  writeAll(2, "separate-stderr\n");
  return {0, WorkerKind::Completed};
}
void inputAndStreams() {
  Input input("raw-input-without-newline");
  Capture capture;
  const auto result = run(input, capture, echo);
  require(result.exitCode == 0 && !result.error, "echo succeeds");
  require(capture.wire.find("raw-input-without-newline") != std::string::npos,
          "finite input forwarded");
  require(capture.wire.find("separate-stderr") != std::string::npos &&
          capture.wire.find("\"event\":\"stderr\"") != std::string::npos,
          "stderr identity retained");
  require(!capture.writer.terminalWritten(), "caller owns terminal");
  require(capture.writer.done(result.exitCode) == WriteResult::Ok, "terminal after drain");
}
void largeInputAndRetention() {
  Input input(std::string(1048576, 'x'));
  Capture capture;
  const auto result = run(input, capture, echo);
  require(result.exitCode == 0 && !result.error, "full finite input is drained");
  require(capture.writer.outputTruncated(), "retention limit marked");
  require(!capture.writer.transportExhausted(), "retention does not stop worker");
}
WorkerCompletion unexpectedLaunch(void*) { _exit(91); }
void inputRejectedBeforeLaunch() {
  Input input("forbidden");
  Capture capture;
  ProcessOptions options;
  options.inputFd = input.fd;
  options.stdinPresent = false;
  const auto result = superviseProcess(options, unexpectedLaunch, nullptr, capture.writer);
  require(!result.workerStarted && result.cleanupConfirmed &&
          result.error == ErrorCode::BadRequest,
          "stdinPresent=false rejects as bad_request before launch");
  Input oversized(std::string(1048577, 'z'));
  options.inputFd = oversized.fd;
  options.stdinPresent = true;
  const auto large = superviseProcess(options, unexpectedLaunch, nullptr, capture.writer);
  require(!large.workerStarted && large.error == ErrorCode::PayloadTooLarge,
          "oversize rejected before launch");
}
void inputDeadline() {
  int pipe[2];
  require(::pipe(pipe) == 0, "create unfinished input pipe");
  Capture capture;
  ProcessOptions options;
  options.inputFd = pipe[0];
  options.stdinPresent = true;
  options.timeoutMs = 30;
  const auto result = superviseProcess(options, unexpectedLaunch, nullptr, capture.writer);
  close(pipe[0]); close(pipe[1]);
  require(!result.workerStarted && result.error == ErrorCode::Timeout &&
          result.exitCode == 124, "input EOF shares deadline");
}
WorkerCompletion actualExit(void*) {
  writeAll(1, "before-exit");
  _exit(7);
}
WorkerCompletion killedBySignal(void*) {
  kill(getpid(), SIGKILL);
  _exit(93);
}
WorkerCompletion evaluationFailure(void*) {
  writeAll(2, "invalid Go source");
  return {1, WorkerKind::EvaluationError};
}
void exitClassification() {
  Input input(""); Capture exited;
  auto result = run(input, exited, actualExit);
  require(result.exitCode == 7 && !result.error, "real process exit is program result");
  require(exited.wire.find("before-exit") != std::string::npos, "exit output drained");
  Input second(""); Capture failed;
  result = run(second, failed, evaluationFailure);
  require(result.exitCode == 1 && result.error == ErrorCode::RunFailed,
          "private completion distinguishes evaluator failure");
  Input third(""); Capture killed;
  result = run(third, killed, killedBySignal);
  require(result.cleanupConfirmed && result.exitCode == 137 &&
          result.error == ErrorCode::RunFailed,
          "signal death is observed run_failed, not program done");
}
WorkerCompletion inheritedGroup(void* context) {
  return {getpgrp() == *static_cast<pid_t*>(context) ? 0 : 9, WorkerKind::Completed};
}
void preservesGroup() {
  Input input(""); Capture capture;
  pid_t group = getpgrp();
  const auto result = run(input, capture, inheritedGroup, &group);
  require(result.exitCode == 0, "worker inherits outer process group");
  require(getpgrp() == group, "parent preserves outer process group");
}
WorkerCompletion descendants(void*) {
  int ready[2];
  if (pipe(ready) != 0) return {1, WorkerKind::SetupError};
  const pid_t child = fork();
  if (child < 0) return {1, WorkerKind::SetupError};
  if (child == 0) {
    close(ready[0]);
    signal(SIGTERM, SIG_IGN);
    const pid_t grandchild = fork();
    if (grandchild < 0) _exit(92);
    if (grandchild == 0) {
      writeAll(2, "grandchild-ready");
      writeAll(ready[1], "G");
      for (;;) pause();
    }
    writeAll(1, "child-ready");
    writeAll(ready[1], "C");
    for (;;) pause();
  }
  close(ready[1]);
  char bytes[2];
  std::size_t count = 0;
  while (count != sizeof(bytes)) {
    const ssize_t size = read(ready[0], bytes + count, sizeof(bytes) - count);
    if (size < 0 && errno == EINTR) continue;
    if (size <= 0) return {1, WorkerKind::SetupError};
    count += static_cast<std::size_t>(size);
  }
  close(ready[0]);
  return {0, WorkerKind::Completed};
}
void naturalExitCleansDescendants() {
  Input input(""); Capture capture;
  const auto before = std::chrono::steady_clock::now();
  const auto result = run(input, capture, descendants, nullptr, 6000);
  const auto elapsed = std::chrono::steady_clock::now() - before;
  require(result.exitCode == 0 && !result.error, "natural exit cleans descendants");
  require(elapsed >= std::chrono::seconds(2) && elapsed < std::chrono::seconds(5),
          "TERM-resistant descendants require bounded KILL");
  require(capture.wire.find("child-ready") != std::string::npos &&
          capture.wire.find("grandchild-ready") != std::string::npos,
          "descendant streams drained before completion");
}
WorkerCompletion neverReturns(void*) { for (;;) pause(); }
WorkerCompletion requestCancellation(void*) {
  kill(getppid(), SIGUSR1);
  for (;;) pause();
}
void deadlinesAndCancellation() {
  Input input(""); Capture timed;
  auto result = run(input, timed, neverReturns, nullptr, 30);
  require(result.exitCode == 124 && result.error == ErrorCode::Timeout,
          "timeout waits for observed cleanup");
  struct sigaction action{}, old{};
  action.sa_handler = markCancelled;
  sigemptyset(&action.sa_mask);
  require(sigaction(SIGUSR1, &action, &old) == 0, "install cancellation flag");
  Input second(""); Capture cancelledCapture;
  result = run(second, cancelledCapture, requestCancellation);
  sigaction(SIGUSR1, &old, nullptr);
  cancellation = 0;
  require(result.exitCode == 130 && result.error == ErrorCode::Cancelled,
          "cancellation waits for observed cleanup");
}
WorkerCompletion descriptorCheck(void* context) {
  const auto* descriptors = static_cast<int*>(context);
  const bool kept = fcntl(descriptors[0], F_GETFD) >= 0;
  errno = 0;
  const bool closed = fcntl(descriptors[1], F_GETFD) == -1 && errno == EBADF;
  return {kept && closed ? 0 : 10, WorkerKind::Completed};
}
void descriptorOwnership() {
  Input input(""); Capture capture;
  int descriptors[2] = {open("/dev/null", O_RDONLY), open("/dev/null", O_RDONLY)};
  require(descriptors[0] >= 0 && descriptors[1] >= 0, "create anchor descriptors");
  ProcessOptions options;
  options.inputFd = input.fd;
  options.preservedFds.push_back(descriptors[0]);
  const auto result = superviseProcess(options, descriptorCheck, descriptors, capture.writer);
  close(descriptors[0]); close(descriptors[1]);
  require(result.cleanupConfirmed && result.exitCode == 0 && !result.error,
          "only assigned anchors survive fork setup");
}
WorkerCompletion continuousOutput(void*) {
  const std::string bytes(4096, 'x');
  for (;;) writeAll(1, bytes);
}
void stopDuringDrainStartsCleanupBeforeNextFrame() {
  struct CleanupState {
    int calls = 0;
    int outputFramesBeforeCleanup = 0;
    std::chrono::steady_clock::time_point deadline;
  } cleanup;
  Input input("");
  EventWriter writer{TrustedSession{
      "0123456789abcdef0123456789abcdef",
      TrustedLease{"com.azurekiln.qfli.go.toolchain", "1",
                   AndroidAbi::X86_64, std::string(64, 'a')}},
      EventLimits{}, [&](std::string_view frame) {
        if (frame.find("\"event\":\"stdout\"") != std::string_view::npos) {
          if (cleanup.calls == 0) ++cleanup.outputFramesBeforeCleanup;
          cancellation = 1;
        }
        return true;
      }};
  require(writer.accept() == WriteResult::Ok, "accept drain cancellation request");
  ProcessOptions options;
  options.inputFd = input.fd;
  options.timeoutMs = 3000;
  options.cancelled = &cancellation;
  options.cleanupStarted = [](void* context,
                              std::chrono::steady_clock::time_point deadline) noexcept {
    auto& state = *static_cast<CleanupState*>(context);
    ++state.calls;
    state.deadline = deadline;
  };
  options.cleanupContext = &cleanup;
  const auto before = std::chrono::steady_clock::now();
  const auto result = superviseProcess(options, continuousOutput, nullptr, writer);
  cancellation = 0;
  require(result.cleanupConfirmed && result.exitCode == 130 &&
          result.error == ErrorCode::Cancelled, "drain cancellation confirms cleanup");
  require(cleanup.calls == 1, "cleanup deadline notified once");
  require(cleanup.outputFramesBeforeCleanup == 1,
          "cancellation checked before another drain frame");
  require(cleanup.deadline >= before + kProcessCleanupBudget &&
          cleanup.deadline <= std::chrono::steady_clock::now() + kProcessCleanupBudget,
          "transport uses the shared cleanup budget");
}

WorkerCompletion incompleteOutputUntilStop(void* context) {
  writeAll(1, "\xe2");
  writeAll(2, "\xf0\x9f");
  if (*static_cast<bool*>(context)) kill(getppid(), SIGUSR1);
  for (;;) pause();
}

void transportExhaustionDuringStopKeepsTerminal() {
  struct SignalRestore {
    struct sigaction previous{};
    ~SignalRestore() {
      sigaction(SIGUSR1, &previous, nullptr);
      cancellation = 0;
    }
  } restore;
  struct sigaction action{};
  action.sa_handler = markCancelled;
  sigemptyset(&action.sa_mask);
  require(sigaction(SIGUSR1, &action, &restore.previous) == 0,
          "install drain cancellation handler");

  for (bool eventLimit : {true, false}) {
    // Probe the real writer's allowance, then seed a fresh writer just before
    // exhaustion. Escaped controls reach the wire budget before retention;
    // single-byte events reach the event budget first.
    const std::string chunk(eventLimit ? 1 : 16, eventLimit ? 'a' : '\0');
    Capture probe;
    std::size_t primeCount = 0;
    for (std::size_t i = 0; i <= EventWriter::kMaxEvents; ++i) {
      const auto written = probe.writer.feed(ProgramStream::Stdout, chunk);
      if (written == WriteResult::OutputLimit) break;
      require(written == WriteResult::Ok, "prime transport probe");
      ++primeCount;
    }
    require(probe.writer.transportExhausted(), "probe reaches transport limit");
    require((probe.writer.eventsWritten() == EventWriter::kMaxEvents - 1) == eventLimit,
            "probe distinguishes event and wire limits");
    // Leave one nonterminal slot. Each pipe's EOF emits a replacement scalar,
    // so the second EOF reaches the event limit only after stop is latched.
    if (eventLimit) --primeCount;

    for (bool cancel : {false, true}) {
      Input input("");
      Capture capture;
      for (std::size_t i = 0; i < primeCount; ++i)
        require(capture.writer.feed(ProgramStream::Stdout, chunk) == WriteResult::Ok,
                "seed transport without exhaustion");
      require(!capture.writer.transportExhausted() && !capture.writer.outputTruncated(),
              "quota remains before worker launch");
      struct CleanupState {
        EventWriter* writer;
        int calls = 0;
        bool exhaustedAtStop = false;
      } cleanup{&capture.writer};
      ProcessOptions options;
      options.inputFd = input.fd;
      options.timeoutMs = 1000;
      options.cancelled = &cancellation;
      options.cleanupStarted = [](void* context,
                                  std::chrono::steady_clock::time_point) noexcept {
        auto& state = *static_cast<CleanupState*>(context);
        ++state.calls;
        state.exhaustedAtStop = state.writer->transportExhausted();
      };
      options.cleanupContext = &cleanup;
      const auto result = superviseProcess(options, incompleteOutputUntilStop, &cancel,
                                           capture.writer);
      cancellation = 0;
      require(result.workerStarted && result.cleanupConfirmed, "late quota cleanup confirmed");
      int status = 0;
      errno = 0;
      require(waitpid(-1, &status, WNOHANG) == -1 && errno == ECHILD,
              "late quota leaves no owned child");
      require(cleanup.calls == 1 && !cleanup.exhaustedAtStop,
              "timeout/cancellation starts cleanup before quota exhaustion");
      require(capture.writer.transportExhausted() && !capture.writer.ioFailed(),
              "late quota is distinct from sink failure");
      require(result.error == ErrorCode::OutputLimit && result.exitCode == 1,
              "late quota preserves the reserved terminal reason");
      const auto beforeTerminal = capture.writer.eventsWritten();
      require(capture.writer.error(*result.error, result.diagnostic, result.exitCode) ==
                  WriteResult::Ok,
              "late quota terminal emits after confirmed cleanup");
      require(capture.writer.terminalWritten() && capture.writer.outputTruncated() &&
                  capture.writer.eventsWritten() == beforeTerminal + 1,
              "exactly one truncated terminal is emitted");
      require(capture.wire.find("\"code\":\"output_limit\"") != std::string::npos &&
                  capture.wire.find("\"exitCode\":1") != std::string::npos,
              "terminal agrees with driver exit result");
      require(capture.writer.error(*result.error, "duplicate", result.exitCode) ==
                  WriteResult::InvalidState,
              "terminal cannot be repeated");
      require(capture.writer.eventsWritten() <= EventWriter::kMaxEvents &&
                  capture.writer.wireBytesWritten() <= EventWriter::kMaxWireBytes,
              "terminal stays inside both transport budgets");
    }
  }
}

}  // namespace

int main() {
  const struct { const char* name; void (*run)(); } tests[] = {
    {"finite input and separated streams", inputAndStreams},
    {"large input and output retention", largeInputAndRetention},
    {"input rejection before launch", inputRejectedBeforeLaunch},
    {"input deadline", inputDeadline},
    {"program exit and evaluation failure", exitClassification},
    {"inherited process group", preservesGroup},
    {"natural exit cleans child and grandchild", naturalExitCleansDescendants},
    {"timeout and cancellation", deadlinesAndCancellation},
    {"descriptor ownership", descriptorOwnership},
    {"stop between drain frames", stopDuringDrainStartsCleanupBeforeNextFrame},
    {"transport exhaustion during stop", transportExhaustionDuringStopKeepsTerminal},
  };
  int failed = 0;
  for (const auto& test : tests) {
    try { test.run(); std::cout << "PASS " << test.name << '\n'; }
    catch (const std::exception& error) {
      ++failed;
      std::cerr << "FAIL " << test.name << ": " << error.what() << '\n';
    }
  }
  std::cout << (sizeof(tests) / sizeof(tests[0]) - failed) << " passed, "
            << failed << " failed\n";
  return failed == 0 ? 0 : 1;
}
