#ifndef QFLI_TOOLCHAIN_EVENT_STREAM_H_
#define QFLI_TOOLCHAIN_EVENT_STREAM_H_

#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>

namespace qfli::toolchain {

// Next contract a22773e89f6a04bfcb3006342c10da84fd1217cb, sections 4.2/6.3.
// The request parser establishes trust before constructing these values. This
// module does not parse requests or validate session/package/manifest identity.
enum class AndroidAbi { Arm64V8a, X86_64 };

struct TrustedLease {
  std::string packageName;
  std::string longVersionCode;  // Validated canonical decimal string, not a JSON number.
  AndroidAbi abi = AndroidAbi::Arm64V8a;
  std::string manifestSha256;
};

struct TrustedSession {
  std::string sessionId;
  TrustedLease lease;
};

struct EventLimits {
  std::size_t eventLineBytes = 65536;
  std::size_t retainedOutputBytes = 131072;
};

enum class ProgramStream { Stdout, Stderr };
enum class ErrorCode {
  BadRequest,
  UnsupportedAction,
  UnsupportedLanguage,
  ManifestInvalid,
  SignatureMismatch,
  PackageChanged,
  AbiUnsupported,
  ToolchainUnavailable,
  Busy,
  PayloadTooLarge,
  PayloadIntegrity,
  InsufficientSpace,
  CompileFailed,
  RunFailed,
  OutputLimit,
  ProtocolError,
  Timeout,
  Cancelled,
  Internal,
};

enum class WriteResult {
  Ok,
  InvalidState,
  InvalidArgument,
  InvalidLimits,
  OutputLimit,
  IoError,
};

// Emits one valid Unicode scalar at a time. Invalid sequences use the Unicode
// maximal-subpart replacement rule; at most three unfinished bytes are retained.
// Views are valid only inside the callback. A false callback stops this call.
class IncrementalUtf8Decoder {
 public:
  using ScalarSink = std::function<bool(std::string_view)>;
  bool feed(std::string_view bytes, const ScalarSink& sink);
  bool finish(const ScalarSink& sink);

 private:
  std::array<char, 4> pending_{};
  std::size_t used_ = 0;
  std::size_t expected_ = 0;
};

class EventWriter {
 public:
  static constexpr std::size_t kMaxTextBytes = 4096;
  static constexpr std::size_t kMaxFrameBytes = 65536;
  static constexpr std::size_t kMaxRetainedBytes = 131072;
  static constexpr std::size_t kMaxWireBytes = 1048576;
  static constexpr std::size_t kMaxEvents = 8192;

  // One caller serializes ALL calls, including accessors and both program
  // streams. The sink must not reenter the writer. It consumes the complete
  // frame synchronously: true means all bytes reached the output (including
  // any required flush); false/exception means permanent I/O failure, including
  // a partial write. The writer never retries a frame after failure.
  using Sink = std::function<bool(std::string_view)>;
  EventWriter(TrustedSession session, EventLimits limits, Sink sink);
  EventWriter(const EventWriter&) = delete;
  EventWriter& operator=(const EventWriter&) = delete;
  EventWriter(EventWriter&&) = delete;
  EventWriter& operator=(EventWriter&&) = delete;

  WriteResult accept();
  // Input is consumed/discarded by this call; never retry it. Retention overflow
  // still returns Ok and drains later input. OutputLimit/IoError require the
  // owner to stop the tree and continue draining its pipes, without replaying.
  WriteResult feed(ProgramStream stream, std::string_view bytes);
  WriteResult finishStream(ProgramStream stream);

  // Call only after the supervisor has observed termination and drained both
  // pipes. These methods finish pending UTF-8, then emit exactly one terminal.
  // The supplied code is the driver's observed final exit (never inferred here).
  // Program nonzero exits may use done. After transport exhaustion, done is
  // refused; stop the tree and call error(OutputLimit, ..., nonzero exit).
  WriteResult done(int observedExitCode);
  WriteResult error(ErrorCode code, std::string_view diagnostic,
                    int observedExitCode);

  bool terminalWritten() const { return terminal_written_; }
  bool ioFailed() const { return io_failed_; }
  bool transportExhausted() const { return transport_exhausted_; }
  bool outputTruncated() const { return output_truncated_; }
  std::size_t eventsWritten() const { return events_written_; }
  std::size_t wireBytesWritten() const { return wire_bytes_written_; }
  std::size_t retainedTextBytes() const { return retained_text_bytes_; }

 private:
  struct StreamState {
    IncrementalUtf8Decoder decoder;
    bool closed = false;
  };

  StreamState* state(ProgramStream stream);
  WriteResult stateResult() const;
  std::string envelope(std::string_view event, std::size_t seq) const;
  std::size_t terminalReserve() const;
  WriteResult writeFrame(const std::string& frame, bool terminal);
  WriteResult decode(StreamState& state, ProgramStream stream,
                     std::string_view bytes, bool eof);
  WriteResult finishStreams();

  TrustedSession session_;
  EventLimits limits_;
  Sink sink_;
  StreamState stdout_;
  StreamState stderr_;
  bool valid_limits_;
  bool accepted_ = false;
  bool terminal_written_ = false;
  bool io_failed_ = false;
  bool transport_exhausted_ = false;
  bool output_truncated_ = false;
  bool retention_closed_ = false;
  std::size_t terminal_reserve_ = 0;
  std::size_t events_written_ = 0;
  std::size_t wire_bytes_written_ = 0;
  std::size_t retained_text_bytes_ = 0;
};

}  // namespace qfli::toolchain

#endif  // QFLI_TOOLCHAIN_EVENT_STREAM_H_
