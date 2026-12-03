#include "process_supervisor.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <climits>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <string>
#include <sys/prctl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include <utility>

namespace qfli::toolchain {
namespace {
using Clock = std::chrono::steady_clock;
using Time = Clock::time_point;

class Fd {
 public:
  explicit Fd(int value = -1) : value_(value) {}
  ~Fd() { reset(); }
  Fd(Fd&& other) noexcept : value_(other.release()) {}
  Fd& operator=(Fd&& other) noexcept {
    if (this != &other) reset(other.release());
    return *this;
  }
  Fd(const Fd&) = delete;
  Fd& operator=(const Fd&) = delete;
  int get() const { return value_; }
  int release() { return std::exchange(value_, -1); }
  void reset(int value = -1) {
    if (value_ >= 0) close(value_);
    value_ = value;
  }
 private:
  int value_;
};

struct Pipe { Fd read; Fd write; };
bool makePipe(Pipe& pipe) {
  int descriptors[2];
  if (pipe2(descriptors, O_CLOEXEC) != 0) return false;
  pipe.read.reset(descriptors[0]);
  pipe.write.reset(descriptors[1]);
  return true;
}
bool nonblocking(int fd) {
  const int flags = fcntl(fd, F_GETFL);
  return flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}
bool cancelled(const ProcessOptions& options) {
  return options.cancelled != nullptr && *options.cancelled != 0;
}
int milliseconds(Time deadline) {
  const auto value = std::chrono::duration_cast<std::chrono::milliseconds>(
      deadline - Clock::now()).count();
  return value <= 0 ? 0 : static_cast<int>(std::min<decltype(value)>(value, 20));
}
ProcessResult failure(ErrorCode code, std::string_view diagnostic, int exit = 1) {
  return {exit, code, diagnostic, true, false};
}

// The parent is single-threaded and the sole waiter. An unreaped direct child
// cannot have its PID reused between enumeration, WNOHANG and kill. Descendants
// become direct children through subreaper adoption after their parent exits.
bool children(std::vector<pid_t>& result) {
  result.clear();
  const std::string name = "/proc/self/task/" + std::to_string(getpid()) +
                           "/children";
  Fd fd(open(name.c_str(), O_RDONLY | O_CLOEXEC));
  if (fd.get() < 0) return false;
  std::string text;
  std::array<char, 4096> bytes{};
  for (;;) {
    const ssize_t size = read(fd.get(), bytes.data(), bytes.size());
    if (size < 0 && errno == EINTR) continue;
    if (size < 0) return false;
    if (size == 0) break;
    if (text.size() + static_cast<std::size_t>(size) > 1048576) return false;
    text.append(bytes.data(), static_cast<std::size_t>(size));
  }
  const char* position = text.data();
  const char* end = position + text.size();
  while (position != end) {
    if (*position == ' ' || *position == '\n') { ++position; continue; }
    int pid = 0;
    const auto parsed = std::from_chars(position, end, pid);
    if (parsed.ec != std::errc{} || parsed.ptr == position || pid <= 0) return false;
    result.push_back(static_cast<pid_t>(pid));
    position = parsed.ptr;
  }
  return true;
}

bool closeUnowned(const std::vector<int>& preserved, int statusFd) {
  DIR* directory = opendir("/proc/self/fd");
  if (directory == nullptr) return false;
  const int ownDirectory = dirfd(directory);
  bool ok = true;
  for (;;) {
    errno = 0;
    dirent* item = readdir(directory);
    if (item == nullptr) { if (errno != 0) ok = false; break; }
    int fd = -1;
    const char* end = item->d_name + std::strlen(item->d_name);
    const auto parsed = std::from_chars(item->d_name, end, fd);
    if (parsed.ec != std::errc{} || parsed.ptr != end || fd <= 2 ||
        fd == ownDirectory || fd == statusFd) continue;
    if (std::find(preserved.begin(), preserved.end(), fd) == preserved.end())
      close(fd);
  }
  closedir(directory);
  return ok;
}

bool writeStatus(int fd, const unsigned char* data, std::size_t length) {
  // <=4 bytes, one writer, blocking private pipe; no unbounded diagnostics.
  for (;;) {
    const ssize_t size = write(fd, data, length);
    if (size < 0 && errno == EINTR) continue;
    return size == static_cast<ssize_t>(length);
  }
}

[[noreturn]] void childMain(const ProcessOptions& options, const Pipe& input,
                          const Pipe& output, const Pipe& error,
                          const Pipe& status, pid_t expectedParent,
                          WorkerEntry worker, void* context) {
  // No process-group operation here: Next's supervisor owns the session PGID.
  struct sigaction defaults{};
  defaults.sa_handler = SIG_DFL;
  sigemptyset(&defaults.sa_mask);
  sigaction(SIGTERM, &defaults, nullptr);
  sigaction(SIGINT, &defaults, nullptr);
  sigaction(SIGPIPE, &defaults, nullptr);
  bool ready = prctl(PR_SET_PDEATHSIG, SIGKILL) == 0 &&
               getppid() == expectedParent;
  ready = ready && dup2(input.read.get(), STDIN_FILENO) >= 0 &&
          dup2(output.write.get(), STDOUT_FILENO) >= 0 &&
          dup2(error.write.get(), STDERR_FILENO) >= 0;
  ready = ready && (options.workingDirectoryFd < 0 ||
                   fchdir(options.workingDirectoryFd) == 0);
  ready = ready && closeUnowned(options.preservedFds, status.write.get());
  const unsigned char start = ready ? 'S' : 'F';
  if (!writeStatus(status.write.get(), &start, 1) || !ready) _exit(1);
  WorkerCompletion completed;
  try { completed = worker(context); }
  catch (...) { completed = {1, WorkerKind::SetupError}; }
  if (completed.exitCode < 0 || completed.exitCode > 255 ||
      static_cast<unsigned>(completed.kind) >
          static_cast<unsigned>(WorkerKind::SetupError)) {
    completed = {1, WorkerKind::SetupError};
  }
  const std::array<unsigned char, 3> message = {
      'C', static_cast<unsigned char>(completed.kind),
      static_cast<unsigned char>(completed.exitCode)};
  if (!writeStatus(status.write.get(), message.data(), message.size())) _exit(1);
  _exit(completed.exitCode);
}

int observedExit(int status) {
  if (WIFEXITED(status)) return WEXITSTATUS(status);
  if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
  return 1;
}

}  // namespace

ProcessResult superviseProcess(const ProcessOptions& options,
                               WorkerEntry worker, void* context,
                               EventWriter& events) {
  const Time deadline = Clock::now() + std::chrono::milliseconds(options.timeoutMs);
  if (worker == nullptr || options.timeoutMs == 0 || options.timeoutMs > 120000 ||
      options.stdinBytesLimit > 1048576 || options.inputFd < 0)
    return failure(ErrorCode::Internal, "Invalid process configuration.");
  for (int fd = 0; fd != 3; ++fd) {
    if (fcntl(fd, F_GETFD) < 0)
      return failure(ErrorCode::Internal, "Missing process standard descriptor.");
  }
  const int inputFlags = fcntl(options.inputFd, F_GETFL);
  if (inputFlags < 0 || !nonblocking(options.inputFd))
    return failure(ErrorCode::Internal, "Cannot read finite program input.");
  std::string finiteInput;
  std::array<char, 8192> bytes{};
  std::optional<ProcessResult> inputFailure;
  for (;;) {
    if (cancelled(options)) {
      inputFailure = failure(ErrorCode::Cancelled, "Run cancelled.", 130); break;
    }
    if (Clock::now() >= deadline) {
      inputFailure = failure(ErrorCode::Timeout, "Run deadline exceeded.", 124); break;
    }
    const ssize_t size = read(options.inputFd, bytes.data(), bytes.size());
    if (size == 0) break;
    if (size > 0) {
      const auto count = static_cast<std::size_t>(size);
      if (!options.stdinPresent) {
        inputFailure = failure(ErrorCode::BadRequest,
            "Program input is forbidden by stdinPresent."); break;
      }
      if (count > options.stdinBytesLimit - finiteInput.size()) {
        inputFailure = failure(ErrorCode::PayloadTooLarge,
            "Program input exceeds the declared limit."); break;
      }
      finiteInput.append(bytes.data(), count);
      continue;
    }
    if (errno == EINTR) continue;
    if (errno != EAGAIN && errno != EWOULDBLOCK) {
      inputFailure = failure(ErrorCode::Internal, "Cannot read finite program input."); break;
    }
    pollfd pending{options.inputFd, POLLIN, 0};
    if (poll(&pending, 1, milliseconds(deadline)) < 0 && errno != EINTR) {
      inputFailure = failure(ErrorCode::Internal, "Cannot wait for program input."); break;
    }
  }
  if (fcntl(options.inputFd, F_SETFL, inputFlags) != 0)
    return failure(ErrorCode::Internal, "Cannot restore input descriptor state.");
  if (inputFailure) return *inputFailure;

  int previousSubreaper = 0;
  std::vector<pid_t> owned;
  if (prctl(PR_GET_CHILD_SUBREAPER, &previousSubreaper) != 0 ||
      !children(owned) || !owned.empty() ||
      prctl(PR_SET_CHILD_SUBREAPER, 1) != 0)
    return failure(ErrorCode::Internal, "Child cleanup supervision is unavailable.");
  struct SubreaperRestore {
    int previous;
    bool safe = true;
    ~SubreaperRestore() { if (safe) prctl(PR_SET_CHILD_SUBREAPER, previous); }
  } restore{previousSubreaper};
  Pipe input, output, error, status;
  if (!makePipe(input) || !makePipe(output) || !makePipe(error) || !makePipe(status) ||
      !nonblocking(input.write.get()) || !nonblocking(output.read.get()) ||
      !nonblocking(error.read.get()) || !nonblocking(status.read.get()))
    return failure(ErrorCode::Internal, "Cannot create worker pipes.");

  struct sigaction ignore{}, oldPipe{};
  ignore.sa_handler = SIG_IGN;
  sigemptyset(&ignore.sa_mask);
  if (sigaction(SIGPIPE, &ignore, &oldPipe) != 0)
    return failure(ErrorCode::Internal, "Cannot protect worker input writes.");
  struct PipeSignalRestore {
    struct sigaction previous;
    ~PipeSignalRestore() { sigaction(SIGPIPE, &previous, nullptr); }
  } pipeSignal{oldPipe};
  if (cancelled(options) || Clock::now() >= deadline)
    return failure(cancelled(options) ? ErrorCode::Cancelled : ErrorCode::Timeout,
                   "Run stopped before worker launch.", cancelled(options) ? 130 : 124);
  const pid_t parent = getpid();
  const pid_t workerPid = fork();
  if (workerPid < 0) return failure(ErrorCode::Internal, "Cannot fork worker.");
  if (workerPid == 0)
    childMain(options, input, output, error, status, parent, worker, context);
  input.read.reset(); output.write.reset(); error.write.reset(); status.write.reset();
  if (finiteInput.empty()) input.write.reset();
  std::size_t inputPosition = 0;
  std::string control;
  bool workerReaped = false;
  int workerStatus = 0;
  bool childrenEmpty = false;
  bool inspectionFailed = false;
  std::optional<Time> stopping;
  std::optional<ErrorCode> reason;
  std::string_view diagnostic;
  auto stop = [&](std::optional<ErrorCode> code, std::string_view message) {
    if (!stopping) {
      stopping = Clock::now();
      if (options.cleanupStarted != nullptr)
        options.cleanupStarted(options.cleanupContext, *stopping + kProcessCleanupBudget);
    }
    if (code && !reason) { reason = code; diagnostic = message; }
    input.write.reset();
  };
  auto checkStop = [&]() {
    if (cancelled(options)) stop(ErrorCode::Cancelled, "Run cancelled.");
    if (Clock::now() >= deadline) stop(ErrorCode::Timeout, "Run deadline exceeded.");
  };
  auto writerResult = [&](WriteResult value) {
    if (value == WriteResult::Ok) return;
    if (value == WriteResult::OutputLimit) {
      constexpr std::string_view message = "Program output exceeds transport limits.";
      stop(ErrorCode::OutputLimit, message);
      // Cleanup may exhaust transport after timeout/cancellation was latched.
      // The reserved terminal then requires output_limit. Preserve the original
      // stop/deadline, but report the quota failure instead of losing that frame.
      reason = ErrorCode::OutputLimit;
      diagnostic = message;
    } else {
      stop(ErrorCode::Internal, "Cannot deliver program output.");
    }
  };
  auto drain = [&](Fd& fd, ProgramStream stream) {
    if (fd.get() < 0) return;
    const bool alreadyStopping = stopping.has_value();
    checkStop();
    // Return to child signaling immediately when a write crossed the execution
    // deadline. A cleanup deadline never renews on later drain calls.
    if ((!alreadyStopping && stopping) ||
        (stopping && Clock::now() >= *stopping + kProcessCleanupBudget)) return;
    // One small read per stream/loop bounds time before the next kill/reap pass.
    // Invalid UTF-8 expands by at most 3x, so 1024 input bytes plus a pending
    // scalar still fit one 4096-byte event and one bounded sink call.
    {
      const ssize_t size = read(fd.get(), bytes.data(), 1024);
      if (size > 0) {
        if (!events.ioFailed() && !events.transportExhausted())
          writerResult(events.feed(stream, std::string_view(bytes.data(),
                                    static_cast<std::size_t>(size))));
        return;
      }
      if (size < 0 && errno == EINTR) return;
      if (size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return;
      if (size < 0) stop(ErrorCode::Internal, "Cannot drain worker output.");
      fd.reset();
      if (!events.ioFailed() && !events.transportExhausted())
        writerResult(events.finishStream(stream));
      return;
    }
  };

  for (;;) {
    checkStop();
    if (!children(owned)) {
      inspectionFailed = true;
      stop(ErrorCode::Internal, "Cannot inspect owned children.");
      // The unreaped direct worker PID remains ours even if procfs failed.
      owned.clear();
      if (!workerReaped) owned.push_back(workerPid);
    }
    childrenEmpty = owned.empty() && !inspectionFailed;
    for (pid_t pid : owned) {
      int childStatus = 0;
      const pid_t reaped = waitpid(pid, &childStatus, WNOHANG);
      if (reaped == pid) {
        childrenEmpty = false;  // Re-enumerate newly adopted children next turn.
        if (pid == workerPid) {
          workerReaped = true;
          workerStatus = childStatus;
          stop(std::nullopt, {});  // Natural completion also cleans descendants.
        }
      } else if (reaped == 0 && stopping) {
        const int signal = Clock::now() - *stopping >= kProcessTerminateGrace ? SIGKILL : SIGTERM;
        if (kill(pid, signal) != 0 && errno != ESRCH) {
          inspectionFailed = true;
          stop(ErrorCode::Internal, "Cannot signal an owned child.");
        }
      } else if (reaped < 0 && errno != EINTR) {
        inspectionFailed = true;
        stop(ErrorCode::Internal, "Cannot reap an owned child.");
      }
    }
    const bool stopWasSignalled = stopping.has_value();
    drain(output.read, ProgramStream::Stdout);
    // Output delivery may have crossed a deadline or observed cancellation.
    // Give the next loop's signal/reap pass priority over another stream write.
    checkStop();
    if (!stopWasSignalled && stopping) continue;
    drain(error.read, ProgramStream::Stderr);
    checkStop();
    if (!stopWasSignalled && stopping) continue;
    if (status.read.get() >= 0) {
      const ssize_t size = read(status.read.get(), bytes.data(), bytes.size());
      if (size > 0) {
        if (control.size() + static_cast<std::size_t>(size) > 4) {
          stop(ErrorCode::Internal, "Invalid private worker status.");
          status.read.reset();
        } else control.append(bytes.data(), static_cast<std::size_t>(size));
      } else if (size == 0) status.read.reset();
      else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
        stop(ErrorCode::Internal, "Cannot read private worker status.");
        status.read.reset();
      }
    }
    if (input.write.get() >= 0) {
      const ssize_t size = write(input.write.get(), finiteInput.data() + inputPosition,
                                finiteInput.size() - inputPosition);
      if (size > 0) {
        inputPosition += static_cast<std::size_t>(size);
        if (inputPosition == finiteInput.size()) input.write.reset();
      } else if (size < 0 && errno == EPIPE) input.write.reset();
      else if (size < 0 && errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK)
        stop(ErrorCode::Internal, "Cannot forward program input.");
    }
    const bool drained = output.read.get() < 0 && error.read.get() < 0 &&
                         status.read.get() < 0;
    if (workerReaped && childrenEmpty && drained) break;
    if (stopping && Clock::now() - *stopping >= kProcessCleanupBudget) {
      restore.safe = false;
      return {1, ErrorCode::Internal, "Worker cleanup is unconfirmed.", false, true};
    }
    std::array<pollfd, 4> pending{{
      {output.read.get(), POLLIN, 0}, {error.read.get(), POLLIN, 0},
      {status.read.get(), POLLIN, 0}, {input.write.get(), POLLOUT, 0}}};
    const Time next = stopping ? *stopping + kProcessCleanupBudget : deadline;
    if (poll(pending.data(), pending.size(), milliseconds(next)) < 0 && errno != EINTR)
      stop(ErrorCode::Internal, "Cannot wait for worker pipes.");
  }
  const int exit = observedExit(workerStatus);
  if (reason) {
    const int code = *reason == ErrorCode::Timeout ? 124 :
                     *reason == ErrorCode::Cancelled ? 130 : 1;
    return {code, reason, diagnostic, true, true};
  }
  if (control == "S") {
    if (WIFEXITED(workerStatus)) return {exit, std::nullopt, {}, true, true};
    return {exit, ErrorCode::RunFailed, "Worker terminated by a signal.", true, true};
  }
  if (control.size() != 4 || control[0] != 'S' || control[1] != 'C' ||
      static_cast<unsigned char>(control[2]) >
          static_cast<unsigned char>(WorkerKind::SetupError) ||
      static_cast<unsigned char>(control[3]) != exit)
    return {1, ErrorCode::Internal, "Invalid private worker completion.", true, true};
  switch (static_cast<WorkerKind>(control[2])) {
    case WorkerKind::Completed: return {exit, std::nullopt, {}, true, true};
    case WorkerKind::EvaluationError:
      return {exit == 0 ? 1 : exit, ErrorCode::RunFailed,
              "Go evaluation failed.", true, true};
    case WorkerKind::InvalidConfig:
    case WorkerKind::SetupError:
      return {exit == 0 ? 1 : exit, ErrorCode::Internal,
              "Worker runtime setup failed.", true, true};
  }
  return {1, ErrorCode::Internal, "Invalid private worker completion.", true, true};
}

}  // namespace qfli::toolchain
