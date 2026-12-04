#ifndef QFLI_TOOLCHAIN_PROCESS_SUPERVISOR_H_
#define QFLI_TOOLCHAIN_PROCESS_SUPERVISOR_H_

#include "event_stream.h"

#include <csignal>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string_view>
#include <vector>

namespace qfli::toolchain {

// Private fork boundary, never an argv switch or an extension protocol field.
enum class WorkerKind : std::uint8_t {
  Completed = 0,
  EvaluationError = 1,
  InvalidConfig = 2,
  SetupError = 3,
};
struct WorkerCompletion {
  int exitCode = 1;
  WorkerKind kind = WorkerKind::SetupError;
};
using WorkerEntry = WorkerCompletion (*)(void* context);
inline constexpr auto kProcessTerminateGrace = std::chrono::seconds(2);
inline constexpr auto kProcessCleanupBudget =
    kProcessTerminateGrace + std::chrono::seconds(3);
using CleanupStarted = void (*)(void* context,
                               std::chrono::steady_clock::time_point deadline) noexcept;

struct ProcessOptions {
  int inputFd = 0;
  int workingDirectoryFd = -1;
  bool stdinPresent = false;
  std::size_t stdinBytesLimit = 1048576;
  std::uint32_t timeoutMs = 120000;
  // Borrowed descriptors retained across fork. Everything else above fd2 is
  // closed in the child, apart from the private completion pipe.
  std::vector<int> preservedFds;
  // Signal handlers may only set this flag. The parent owns the stop sequence.
  const volatile std::sig_atomic_t* cancelled = nullptr;
  // Parent-only notification, once at the first stop/natural child completion.
  // It updates transport's cleanup deadline without extending execution time.
  CleanupStarted cleanupStarted = nullptr;
  void* cleanupContext = nullptr;
};

struct ProcessResult {
  int exitCode = 1;
  std::optional<ErrorCode> error;
  std::string_view diagnostic;
  bool cleanupConfirmed = false;
  bool workerStarted = false;
};

// Linux/Android, single-threaded parent with no unrelated children. The caller
// has already emitted accepted and completed semantic request validation.
// Buffer finite input before fork; fork before any worker runtime dlopen.
// Inherit Next's PGID and never signal that group. A Linux subreaper owns only
// actual children/adopted descendants, then TERM/2s/KILL/reap and pipe draining.
// This is not Next's final authenticated group-cleanup acknowledgement.
// Feeds program output only: the caller emits a terminal only when cleanup is
// confirmed. A blocked/unconfirmed cleanup must remain an outer-host failure.
ProcessResult superviseProcess(const ProcessOptions& options,
                               WorkerEntry worker, void* context,
                               EventWriter& events);

}  // namespace qfli::toolchain

#endif  // QFLI_TOOLCHAIN_PROCESS_SUPERVISOR_H_
