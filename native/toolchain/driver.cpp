#include "event_stream.h"
#include "process_supervisor.h"
#include "request.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <optional>
#include <poll.h>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>
#if defined(__ANDROID__)
#include <android/dlext.h>
#endif

namespace qfli::toolchain {
namespace {
using Clock = std::chrono::steady_clock;
using Time = Clock::time_point;
volatile std::sig_atomic_t stopRequested = 0;
void requestStop(int) { stopRequested = 1; }

class ProtocolSink {
 public:
  explicit ProtocolSink(Time deadline) : deadline_(deadline) {
    // The frozen host launches a ProcessBuilder pipe. Reject files/devices:
    // O_NONBLOCK does not bound regular-file storage I/O or device writes.
    struct stat output{};
    if (fstat(STDOUT_FILENO, &output) != 0 ||
        (!S_ISFIFO(output.st_mode) && !S_ISSOCK(output.st_mode))) return;
    flags_ = fcntl(STDOUT_FILENO, F_GETFL);
    ready_ = flags_ >= 0 && fcntl(STDOUT_FILENO, F_SETFL, flags_ | O_NONBLOCK) == 0;
  }
  ~ProtocolSink() {
    if (flags_ >= 0) fcntl(STDOUT_FILENO, F_SETFL, flags_);
  }
  void setDeadline(Time deadline) { deadline_ = deadline; }
  void beginCleanup(Time deadline) { deadline_ = std::min(deadline_, deadline); }
  void beginTerminal() {
    deadline_ = Clock::now() + std::chrono::milliseconds(250);
  }
  bool write(std::string_view frame) {
    if (!ready_ || failed_) return false;
    // A host which stops consuming stdout cannot stall cleanup. Once a frame
    // is partially delivered, failure is permanent and the writer never retries.
    const Time deadline = std::min(deadline_, Clock::now() +
                                             std::chrono::milliseconds(250));
    while (!frame.empty()) {
      // Cancellation belongs to the supervisor. It must not poison the sink:
      // accepted and drained program output still precede a correlated terminal.
      if (Clock::now() >= deadline) {
        failed_ = true; return false;
      }
      const ssize_t count = ::write(STDOUT_FILENO, frame.data(), frame.size());
      if (count > 0) { frame.remove_prefix(static_cast<std::size_t>(count)); continue; }
      if (count < 0 && errno == EINTR) continue;
      if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
        pollfd pending{STDOUT_FILENO, POLLOUT, 0};
        if (poll(&pending, 1, 10) >= 0 || errno == EINTR) continue;
      }
      failed_ = true; return false;
    }
    return true;
  }
 private:
  Time deadline_;
  int flags_ = -1;
  bool ready_ = false;
  bool failed_ = false;
};

int rejectUntrusted() {
  // The untrusted path emits no stdout. A blocked raw stderr is bounded too.
  struct stat error{};
  if (fstat(STDERR_FILENO, &error) != 0 ||
      (!S_ISFIFO(error.st_mode) && !S_ISSOCK(error.st_mode)))
    return kUntrustedRequestExitCode;
  const int flags = fcntl(STDERR_FILENO, F_GETFL);
  if (flags >= 0 && fcntl(STDERR_FILENO, F_SETFL, flags | O_NONBLOCK) == 0) {
    std::string_view remaining = kUntrustedRequestDiagnostic;
    const Time deadline = Clock::now() + std::chrono::milliseconds(100);
    while (!remaining.empty() && Clock::now() < deadline) {
      const ssize_t count = write(STDERR_FILENO, remaining.data(), remaining.size());
      if (count > 0) { remaining.remove_prefix(static_cast<std::size_t>(count)); continue; }
      if (count < 0 && errno == EINTR) continue;
      if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
        pollfd pending{STDERR_FILENO, POLLOUT, 0};
        if (poll(&pending, 1, 10) >= 0 || errno == EINTR) continue;
      }
      break;
    }
    fcntl(STDERR_FILENO, F_SETFL, flags);
  }
  return kUntrustedRequestExitCode;
}

std::string quote(std::string_view text) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result = "\"";
  for (unsigned char value : text) {
    if (value == '"' || value == '\\') {
      result.push_back('\\'); result.push_back(static_cast<char>(value));
    } else if (value < 0x20) {
      result.append("\\u00");
      result.push_back(hex[value >> 4]); result.push_back(hex[value & 15]);
    } else result.push_back(static_cast<char>(value));
  }
  result.push_back('"');
  return result;
}

std::string workerConfig(const GoRequest& request) {
  std::string argv = "[";
  for (const auto& value : request.argv) {
    if (argv.size() != 1) argv.push_back(',');
    argv += quote(value);
  }
  argv.push_back(']');
  const std::string entry = request.projectRoot == "/" ? "/" + request.entry
      : request.projectRoot + "/" + request.entry;
  // This closed seven-field record is private to our C ABI, not the Next wire.
  // Go borrows/duplicates the descriptors; paths are canonical identity labels.
  return "{\"projectRoot\":" + quote(request.projectRoot) +
      ",\"entryPath\":" + quote(entry) +
      ",\"temporaryDirectory\":" + quote(request.outputDir) +
      ",\"argv\":" + argv +
      ",\"projectFd\":" + std::to_string(request.projectDirectory.get()) +
      ",\"entryFd\":" + std::to_string(request.entryFile.get()) +
      ",\"temporaryFd\":" + std::to_string(request.outputDirectory.get()) + "}";
}

bool sameFile(const struct stat& left, const struct stat& right) {
  return left.st_dev == right.st_dev && left.st_ino == right.st_ino &&
         left.st_mode == right.st_mode;
}

struct RuntimeFile {
  std::string path;
  OwnedFd directory;
  OwnedFd file;
  struct stat identity{};
};

std::optional<RuntimeFile> siblingRuntime() {
  // /proc/self/exe is the kernel's executing-file identity. Never argv[0], cwd,
  // LD_LIBRARY_PATH or a public request field. Next separately owns the signed
  // installed snapshot/lease checks. Do not invent a second package verifier.
  std::array<char, PATH_MAX + 1> buffer{};
  const ssize_t length = readlink("/proc/self/exe", buffer.data(), buffer.size());
  if (length <= 0 || static_cast<std::size_t>(length) >= buffer.size()) return std::nullopt;
  const std::string executable(buffer.data(), static_cast<std::size_t>(length));
  constexpr std::string_view basename = "libqfli_toolchain.so";
  const auto split = executable.rfind('/');
  if (split == std::string::npos || executable.front() != '/' ||
      executable.substr(split + 1) != basename) return std::nullopt;
  const std::string directoryName = split == 0 ? "/" : executable.substr(0, split);
  OwnedFd directory(open("/", O_PATH | O_DIRECTORY | O_CLOEXEC));
  if (!directory) return std::nullopt;
  std::size_t position = 1;
  while (position < directoryName.size()) {
    const auto end = directoryName.find('/', position);
    const auto count = end == std::string::npos ? directoryName.size() - position
                                               : end - position;
    const std::string component = directoryName.substr(position, count);
    if (component.empty() || component == "." || component == "..") return std::nullopt;
    OwnedFd next(openat(directory.get(), component.c_str(),
                        O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    if (!next) return std::nullopt;
    directory = std::move(next);
    if (end == std::string::npos) break;
    position = end + 1;
  }
  struct stat running{}, installed{};
  if (stat("/proc/self/exe", &running) != 0 ||
      fstatat(directory.get(), basename.data(), &installed, AT_SYMLINK_NOFOLLOW) != 0 ||
      !S_ISREG(running.st_mode) || !sameFile(running, installed)) return std::nullopt;
  constexpr char runtimeName[] = "libqfli_go_runtime.so";
  OwnedFd file(openat(directory.get(), runtimeName, O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
  struct stat runtime{};
  if (!file || fstat(file.get(), &runtime) != 0 || !S_ISREG(runtime.st_mode) ||
      runtime.st_size <= 0) return std::nullopt;
  return RuntimeFile{(directoryName == "/" ? "/" : directoryName + "/") + runtimeName,
                     std::move(directory), std::move(file), runtime};
}

WorkerCompletion completion(std::string_view receipt) {
  // Go's private struct serializer emits exactly these two fields in this order.
  // Parse its bounded result here; no user-supplied JSON enters this parser.
  constexpr std::string_view prefix = "{\"exitCode\":";
  constexpr std::string_view middle = ",\"kind\":\"";
  if (receipt.substr(0, prefix.size()) != prefix) return {1, WorkerKind::SetupError};
  const char* start = receipt.data() + prefix.size();
  const char* end = receipt.data() + receipt.size();
  int code = -1;
  const auto parsed = std::from_chars(start, end, code);
  if (parsed.ec != std::errc{} || code < 0 || code > 255) return {1, WorkerKind::SetupError};
  std::string_view rest(parsed.ptr, static_cast<std::size_t>(end - parsed.ptr));
  if (rest.substr(0, middle.size()) != middle || rest.size() < middle.size() + 2 ||
      rest.substr(rest.size() - 2) != "\"}") return {1, WorkerKind::SetupError};
  const auto kind = rest.substr(middle.size(), rest.size() - middle.size() - 2);
  if (kind == "completed") return {code, WorkerKind::Completed};
  if (kind == "evaluation_error") return {code, WorkerKind::EvaluationError};
  if (kind == "invalid_config") return {code, WorkerKind::InvalidConfig};
  return {1, WorkerKind::SetupError};
}

WorkerCompletion runRuntime(void* context) {
  auto runtime = siblingRuntime();
  if (!runtime) return {1, WorkerKind::SetupError};
  // Bind the actual dlopen to the no-follow opened file. Checking the pathname
  // again after dlopen alone would be too late to prevent executing a replacement.
#if defined(__ANDROID__)
  android_dlextinfo extension{};
  extension.flags = ANDROID_DLEXT_USE_LIBRARY_FD;
  extension.library_fd = runtime->file.get();
  void* library = android_dlopen_ext(runtime->path.c_str(), RTLD_NOW | RTLD_LOCAL,
                                   &extension);
#else
  const std::string descriptorPath = "/proc/self/fd/" + std::to_string(runtime->file.get());
  void* library = dlopen(descriptorPath.c_str(), RTLD_NOW | RTLD_LOCAL);
#endif
  if (library == nullptr) return {1, WorkerKind::SetupError};
  // An installed update cannot silently redirect the held runtime name. Next
  // invalidates leases; this child never retries against a replacement version.
  struct stat after{};
  if (fstatat(runtime->directory.get(), "libqfli_go_runtime.so", &after,
              AT_SYMLINK_NOFOLLOW) != 0 || !sameFile(runtime->identity, after))
    return {1, WorkerKind::SetupError};
  using Run = char* (*)(char*);
  using Free = void (*)(char*);
  Run run = nullptr;
  Free release = nullptr;
  void* runSymbol = dlsym(library, "QfliGoToolchainRun");
  void* freeSymbol = dlsym(library, "QfliGoFree");
  static_assert(sizeof(run) == sizeof(runSymbol), "POSIX dlsym function pointer");
  static_assert(sizeof(release) == sizeof(freeSymbol), "POSIX dlsym function pointer");
  std::memcpy(&run, &runSymbol, sizeof(run));
  std::memcpy(&release, &freeSymbol, sizeof(release));
  if (run == nullptr || release == nullptr) return {1, WorkerKind::SetupError};
  auto& config = *static_cast<std::string*>(context);
  char* result = run(config.data());
  // Real os.Exit ends this worker and never reaches the receipt path.
  if (result == nullptr) return {1, WorkerKind::SetupError};
  const std::size_t size = strnlen(result, 256);
  const WorkerCompletion returned = size == 256 ? WorkerCompletion{1, WorkerKind::SetupError}
                                               : completion(std::string_view(result, size));
  release(result);
  // Go owns runtime threads until process exit. Never dlclose a live Go runtime.
  return returned;
}

int runDriver(int argc, char** argv) {
  const Time started = Clock::now();
  struct sigaction ignored{}, cancellation{};
  ignored.sa_handler = SIG_IGN;
  sigemptyset(&ignored.sa_mask);
  cancellation.sa_handler = requestStop;
  sigemptyset(&cancellation.sa_mask);
  if (sigaction(SIGPIPE, &ignored, nullptr) != 0 ||
      sigaction(SIGTERM, &cancellation, nullptr) != 0 ||
      sigaction(SIGINT, &cancellation, nullptr) != 0) return rejectUntrusted();
  if (argc != 3 || std::strcmp(argv[1], "--qfli-request") != 0) return rejectUntrusted();
  auto file = readRequestFile(argv[2], static_cast<std::uint32_t>(getuid()));
  if (!file) return rejectUntrusted();
  auto trusted = parseTrustedRequest(file->bytes);
  if (!trusted) return rejectUntrusted();
  ProtocolSink sink(started + std::chrono::milliseconds(120000));
  EventWriter events(trusted->session(), EventLimits{},
                     [&](std::string_view frame) { return sink.write(frame); });
  if (events.accept() != WriteResult::Ok) return 1;
  auto terminalError = [&](ErrorCode code, std::string_view diagnostic, int exit) {
    sink.beginTerminal();
    return events.error(code, diagnostic, exit) == WriteResult::Ok ? exit : 1;
  };
  auto validation = validateGoRequest(*trusted, static_cast<std::uint32_t>(getuid()));
  if (!validation.request) return terminalError(validation.code, validation.diagnostic, 1);
  auto& request = *validation.request;
  const Time deadline = started + std::chrono::milliseconds(request.timeoutMs);
  // Execution stops at deadline; delivering its drained output/terminal has
  // the supervisor's bounded cleanup window, not a fresh execution budget.
  sink.setDeadline(deadline + kProcessCleanupBudget);
  if (stopRequested != 0) return terminalError(ErrorCode::Cancelled, "Run cancelled.", 130);
  auto config = workerConfig(request);
  if (config.size() > 65536)
    return terminalError(ErrorCode::PayloadTooLarge, "Worker configuration exceeds its limit.", 1);
  const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(
      deadline - Clock::now()).count();
  if (remaining <= 0) return terminalError(ErrorCode::Timeout, "Run deadline exceeded.", 124);
  ProcessOptions options;
  options.inputFd = STDIN_FILENO;
  options.workingDirectoryFd = request.projectDirectory.get();
  options.stdinPresent = request.stdinPresent;
  options.stdinBytesLimit = request.stdinBytesLimit;
  options.timeoutMs = static_cast<std::uint32_t>(remaining);
  options.preservedFds = {request.projectDirectory.get(), request.entryFile.get(),
                          request.outputDirectory.get()};
  options.cancelled = &stopRequested;
  options.cleanupStarted = [](void* context, Time cleanupDeadline) noexcept {
    static_cast<ProtocolSink*>(context)->beginCleanup(cleanupDeadline);
  };
  options.cleanupContext = &sink;
  const auto result = superviseProcess(options, runRuntime, &config, events);
  if (!result.cleanupConfirmed || events.ioFailed()) return 1;
  if (result.error) return terminalError(*result.error, result.diagnostic, result.exitCode);
  sink.beginTerminal();
  return events.done(result.exitCode) == WriteResult::Ok ? result.exitCode : 1;
}

}  // namespace
}  // namespace qfli::toolchain

int main(int argc, char** argv) {
  try { return qfli::toolchain::runDriver(argc, argv); }
  catch (...) {
    // Allocation/system exceptions cannot fabricate protocol correlation or a
    // clean-stop assertion. Next's outer supervisor still owns final cleanup.
    return 1;
  }
}
