#ifndef QFLI_TOOLCHAIN_REQUEST_H_
#define QFLI_TOOLCHAIN_REQUEST_H_

#include "event_stream.h"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace qfli::toolchain {

// Next amendment 5, 67b384e0be946af43796852ceb920f15ee0b5c42, sections 4.2/6.1/6.3.
// Amendment 3's compiled-ABI and semantic-NUL rules remain current.
// This is the POSIX/Android request boundary, not a process launcher. No method
// here writes stdout/stderr, changes cwd, creates files, or starts an action.
inline constexpr std::size_t kMaxRequestBytes = 65536;
inline constexpr int kUntrustedRequestExitCode = 2;
inline constexpr std::string_view kUntrustedRequestDiagnostic =
    "Invalid toolchain request.\n";

class OwnedFd {
 public:
  OwnedFd() = default;
  explicit OwnedFd(int value) : value_(value) {}
  ~OwnedFd();
  OwnedFd(OwnedFd&& other) noexcept;
  OwnedFd& operator=(OwnedFd&& other) noexcept;
  OwnedFd(const OwnedFd&) = delete;
  OwnedFd& operator=(const OwnedFd&) = delete;
  int get() const { return value_; }
  explicit operator bool() const { return value_ >= 0; }

 private:
  int value_ = -1;
};

struct RequestFile {
  std::string bytes;
  // Keep the verified mode-0700, caller-owned request parent open. It is not an
  // alternate installed snapshot or an imposed parent for outputDir/assetsRoot.
  OwnedFd sessionDirectory;
};

// Path must be absolute and canonical. Walk every component without following
// links, open the request once, check regular/0600/UID and <=64 KiB, then read
// at most 64 KiB plus one overflow byte. Caller UID comes from the launched
// process identity, not JSON. Failure is always the fixed pre-accept rejection.
std::optional<RequestFile> readRequestFile(std::string_view path,
                                         std::uint32_t expectedCallerUid);

namespace detail { struct RequestDocument; }

class TrustedRequest {
 public:
  const TrustedSession& session() const { return session_; }

 private:
  TrustedRequest(TrustedSession session,
                 std::shared_ptr<const detail::RequestDocument> document);
  TrustedSession session_;
  std::shared_ptr<const detail::RequestDocument> document_;
  friend std::optional<TrustedRequest> parseTrustedRequest(std::string_view);
  friend struct RequestAccess;
};

// Phase 1, after safe read: strict UTF-8/JSON, bounded depth and nodes, no duplicate
// keys, closed top-level and lease keys, trusted protocol/session/lease grammar.
// packageName fullmatches [A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+
// after JSON decoding at 3..223 UTF-8 bytes. Preserve the exact decoded value.
// The lease ABI must match this compiled driver; unsupported builds reject it.
// longVersionCode is a positive decimal string with no leading zero and at most
// 9223372036854775807. Keep it as text, including values above 2^53.
// A null result means empty stdout plus the fixed raw diagnostic and exit 2.
// Missing/wrongly typed semantic fields remain available for phase 2 errors.
// Escaped NUL in semantic strings survives phase 1 for phase 2 bad_request.
std::optional<TrustedRequest> parseTrustedRequest(std::string_view bytes);

struct RequestLimits {
  std::size_t argvCount = 64;
  std::size_t argvBytes = 16384;
  std::size_t stdinBytes = 1048576;
  std::uint32_t timeoutMs = 120000;
};

struct GoRequest {
  std::string projectRoot;
  std::string entry;
  std::string outputDir;
  std::string assetsRoot;
  std::vector<std::string> argv;
  std::uint32_t timeoutMs = 0;
  bool stdinPresent = false;
  std::size_t stdinBytesLimit = 0;
  OwnedFd projectDirectory;
  OwnedFd entryFile;
  OwnedFd outputDirectory;
  OwnedFd assetsDirectory;
};

struct RequestValidation {
  std::optional<GoRequest> request;
  ErrorCode code = ErrorCode::BadRequest;
  std::string_view diagnostic = "Invalid Go request.";
};

// Phase 2: caller MUST first deliver accepted with TrustedRequest::session().
// Accept run/go, lowercase .go, absent/empty options, finite argv, explicit
// stdinPresent and effective timeout. Open/retain all validated source handles;
// entry rejects controls U+0000..001F/007F, backslash and every colon.
// outputDir is caller-owned 0700. Next owns snapshot/lease and assets identity.
// Runtime integration must use these anchored handles or repeat no-follow
// confined opens; validating a path once does not authorize later plain opens.
RequestValidation validateGoRequest(const TrustedRequest& trusted,
                                    std::uint32_t expectedCallerUid,
                                    RequestLimits limits = {});

}  // namespace qfli::toolchain

#endif  // QFLI_TOOLCHAIN_REQUEST_H_
