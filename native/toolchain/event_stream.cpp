#include "event_stream.h"

#include <algorithm>
#include <utility>

namespace qfli::toolchain {
namespace {

constexpr std::string_view kReplacement = "\xef\xbf\xbd";

const char* errorName(ErrorCode code) {
  switch (code) {
    case ErrorCode::BadRequest: return "bad_request";
    case ErrorCode::UnsupportedAction: return "unsupported_action";
    case ErrorCode::UnsupportedLanguage: return "unsupported_language";
    case ErrorCode::ManifestInvalid: return "manifest_invalid";
    case ErrorCode::SignatureMismatch: return "signature_mismatch";
    case ErrorCode::PackageChanged: return "package_changed";
    case ErrorCode::AbiUnsupported: return "abi_unsupported";
    case ErrorCode::ToolchainUnavailable: return "toolchain_unavailable";
    case ErrorCode::Busy: return "busy";
    case ErrorCode::PayloadTooLarge: return "payload_too_large";
    case ErrorCode::PayloadIntegrity: return "payload_integrity";
    case ErrorCode::InsufficientSpace: return "insufficient_space";
    case ErrorCode::CompileFailed: return "compile_failed";
    case ErrorCode::RunFailed: return "run_failed";
    case ErrorCode::OutputLimit: return "output_limit";
    case ErrorCode::ProtocolError: return "protocol_error";
    case ErrorCode::Timeout: return "timeout";
    case ErrorCode::Cancelled: return "cancelled";
    case ErrorCode::Internal: return "internal";
  }
  return nullptr;
}

std::size_t escapedSize(std::string_view text) {
  std::size_t size = 0;
  for (unsigned char c : text) {
    switch (c) {
      case '"': case '\\': case '\b': case '\f': case '\n': case '\r': case '\t':
        size += 2;
        break;
      default:
        size += c < 0x20 ? 6 : 1;
    }
  }
  return size;
}

std::string escape(std::string_view text) {
  constexpr char hex[] = "0123456789abcdef";
  std::string escaped;
  escaped.reserve(escapedSize(text));
  for (unsigned char c : text) {
    switch (c) {
      case '"': escaped += "\\\""; break;
      case '\\': escaped += "\\\\"; break;
      case '\b': escaped += "\\b"; break;
      case '\f': escaped += "\\f"; break;
      case '\n': escaped += "\\n"; break;
      case '\r': escaped += "\\r"; break;
      case '\t': escaped += "\\t"; break;
      default:
        if (c < 0x20) {
          escaped += "\\u00";
          escaped += hex[c >> 4];
          escaped += hex[c & 15];
        } else {
          escaped += static_cast<char>(c);
        }
    }
  }
  return escaped;
}

const char* boolean(bool value) { return value ? "true" : "false"; }

}  // namespace

bool IncrementalUtf8Decoder::feed(std::string_view bytes, const ScalarSink& sink) {
  for (unsigned char byte : bytes) {
    if (used_ != 0) {
      const auto lead = static_cast<unsigned char>(pending_[0]);
      const bool continuation = byte >= 0x80 && byte <= 0xbf;
      const bool valid_second = used_ != 1 ||
          !((lead == 0xe0 && byte < 0xa0) || (lead == 0xed && byte > 0x9f) ||
            (lead == 0xf0 && byte < 0x90) || (lead == 0xf4 && byte > 0x8f));
      if (continuation && valid_second) {
        pending_[used_++] = static_cast<char>(byte);
        if (used_ == expected_) {
          const auto length = used_;
          used_ = 0;
          if (!sink(std::string_view(pending_.data(), length))) return false;
        }
        continue;
      }
      // Replace the unfinished maximal subpart; reprocess this byte so an
      // ASCII character or a new lead byte is never swallowed by bad input.
      used_ = 0;
      if (!sink(kReplacement)) return false;
    }
    if (byte < 0x80) {
      const char ascii = static_cast<char>(byte);
      if (!sink(std::string_view(&ascii, 1))) return false;
    } else if (byte >= 0xc2 && byte <= 0xf4) {
      expected_ = byte < 0xe0 ? 2 : (byte < 0xf0 ? 3 : 4);
      pending_[0] = static_cast<char>(byte);
      used_ = 1;
    } else if (!sink(kReplacement)) {
      return false;
    }
  }
  return true;
}

bool IncrementalUtf8Decoder::finish(const ScalarSink& sink) {
  if (used_ == 0) return true;
  used_ = 0;
  return sink(kReplacement);
}

EventWriter::EventWriter(TrustedSession session, EventLimits limits, Sink sink)
    : session_(std::move(session)),
      limits_{std::min(limits.eventLineBytes, kMaxFrameBytes),
              std::min(limits.retainedOutputBytes, kMaxRetainedBytes)},
      sink_(std::move(sink)),
      valid_limits_(limits.eventLineBytes >= 1024 &&
                    limits.retainedOutputBytes >= 1024) {}

std::string EventWriter::envelope(std::string_view event, std::size_t seq) const {
  return "{\"protocol\":\"qfli-toolchain/1\",\"sessionId\":\"" +
      escape(session_.sessionId) + "\",\"seq\":" + std::to_string(seq) +
      ",\"event\":\"" + std::string(event) + "\"";
}

std::size_t EventWriter::terminalReserve() const {
  // The longest known code has 21 bytes. Reserve an empty error with the
  // largest seq/exit representation and false (one byte longer than true).
  return (envelope("error", kMaxEvents) +
          ",\"code\":\"toolchain_unavailable\",\"text\":\"\",\"exitCode\":255,"
          "\"outputTruncated\":false}\n").size();
}

WriteResult EventWriter::accept() {
  if (io_failed_) return WriteResult::IoError;
  if (accepted_ || terminal_written_) return WriteResult::InvalidState;
  if (!valid_limits_) return WriteResult::InvalidLimits;
  if (!sink_) return WriteResult::InvalidArgument;
  // Bound serialization allocation even if a caller violates the trusted
  // input precondition. Identity syntax itself belongs to the request parser.
  std::size_t remaining = limits_.eventLineBytes;
  for (const auto* value : {&session_.sessionId, &session_.lease.packageName,
                           &session_.lease.longVersionCode,
                           &session_.lease.manifestSha256}) {
    if (value->size() > remaining) return WriteResult::InvalidArgument;
    remaining -= value->size();
  }
  const char* abi = nullptr;
  switch (session_.lease.abi) {
    case AndroidAbi::Arm64V8a: abi = "arm64-v8a"; break;
    case AndroidAbi::X86_64: abi = "x86_64"; break;
  }
  if (abi == nullptr) return WriteResult::InvalidArgument;
  terminal_reserve_ = terminalReserve();
  const std::string frame = envelope("accepted", 1) +
      ",\"lease\":{\"packageName\":\"" + escape(session_.lease.packageName) +
      "\",\"longVersionCode\":\"" + escape(session_.lease.longVersionCode) +
      "\",\"abi\":\"" + abi + "\",\"manifestSha256\":\"" +
      escape(session_.lease.manifestSha256) + "\"}}\n";
  if (frame.size() > limits_.eventLineBytes ||
      terminal_reserve_ > limits_.eventLineBytes) return WriteResult::InvalidArgument;
  const auto result = writeFrame(frame, false);
  if (result == WriteResult::Ok) accepted_ = true;
  return result;
}

EventWriter::StreamState* EventWriter::state(ProgramStream stream) {
  switch (stream) {
    case ProgramStream::Stdout: return &stdout_;
    case ProgramStream::Stderr: return &stderr_;
  }
  return nullptr;
}

WriteResult EventWriter::stateResult() const {
  if (io_failed_) return WriteResult::IoError;
  if (!accepted_ || terminal_written_) return WriteResult::InvalidState;
  return WriteResult::Ok;
}

WriteResult EventWriter::writeFrame(const std::string& frame, bool terminal) {
  if (io_failed_) return WriteResult::IoError;
  const auto reserve = terminal ? 0 : terminal_reserve_;
  const auto max_events = terminal ? kMaxEvents : kMaxEvents - 1;
  const auto remaining = kMaxWireBytes - wire_bytes_written_;
  if (frame.size() > limits_.eventLineBytes || events_written_ >= max_events ||
      frame.size() > remaining || reserve > remaining - frame.size()) {
    transport_exhausted_ = true;
    output_truncated_ = true;
    return WriteResult::OutputLimit;
  }
  try {
    if (!sink_(frame)) {
      io_failed_ = true;
      return WriteResult::IoError;
    }
  } catch (...) {
    io_failed_ = true;
    return WriteResult::IoError;
  }
  wire_bytes_written_ += frame.size();
  ++events_written_;
  if (terminal) terminal_written_ = true;
  return WriteResult::Ok;
}

WriteResult EventWriter::decode(StreamState& stream_state, ProgramStream stream,
                                std::string_view bytes, bool eof) {
  const char* event = stream == ProgramStream::Stdout ? "stdout" : "stderr";
  std::string text;
  text.reserve(kMaxTextBytes);
  std::string frame_prefix = envelope(event, events_written_ + 1) + ",\"text\":\"";
  constexpr std::string_view suffix = "\"}\n";
  std::size_t escaped_bytes = 0;
  WriteResult result = WriteResult::Ok;
  const auto flush = [&]() {
    if (text.empty()) return true;
    result = writeFrame(frame_prefix + escape(text) + std::string(suffix), false);
    text.clear();
    escaped_bytes = 0;
    if (result == WriteResult::Ok)
      frame_prefix = envelope(event, events_written_ + 1) + ",\"text\":\"";
    return result == WriteResult::Ok;
  };
  const IncrementalUtf8Decoder::ScalarSink scalar = [&](std::string_view value) {
    if (retention_closed_) return true;
    if (value.size() > limits_.retainedOutputBytes - retained_text_bytes_) {
      retention_closed_ = true;
      output_truncated_ = true;
      return true;
    }
    const auto escaped_value = escapedSize(value);
    if (text.size() + value.size() > kMaxTextBytes ||
        frame_prefix.size() + suffix.size() + escaped_bytes + escaped_value >
            limits_.eventLineBytes) {
      if (!flush()) return false;
    }
    if (frame_prefix.size() + suffix.size() + escaped_value > limits_.eventLineBytes) {
      transport_exhausted_ = true;
      output_truncated_ = true;
      result = WriteResult::OutputLimit;
      return false;
    }
    text.append(value);
    escaped_bytes += escaped_value;
    retained_text_bytes_ += value.size();
    return true;
  };
  const bool decoded = eof ? stream_state.decoder.finish(scalar)
                           : stream_state.decoder.feed(bytes, scalar);
  if (decoded) flush();
  return result;
}

WriteResult EventWriter::feed(ProgramStream stream, std::string_view bytes) {
  const auto ready = stateResult();
  if (ready != WriteResult::Ok) return ready;
  auto* target = state(stream);
  if (target == nullptr) return WriteResult::InvalidArgument;
  if (target->closed) return WriteResult::InvalidState;
  if (transport_exhausted_) return WriteResult::OutputLimit;
  return decode(*target, stream, bytes, false);
}

WriteResult EventWriter::finishStream(ProgramStream stream) {
  const auto ready = stateResult();
  if (ready != WriteResult::Ok) return ready;
  auto* target = state(stream);
  if (target == nullptr) return WriteResult::InvalidArgument;
  if (target->closed) return WriteResult::InvalidState;
  target->closed = true;
  if (transport_exhausted_) return WriteResult::OutputLimit;
  return decode(*target, stream, {}, true);
}

WriteResult EventWriter::finishStreams() {
  if (!stdout_.closed) {
    const auto result = finishStream(ProgramStream::Stdout);
    if (result != WriteResult::Ok) return result;
  }
  if (!stderr_.closed) return finishStream(ProgramStream::Stderr);
  return WriteResult::Ok;
}

WriteResult EventWriter::done(int observedExitCode) {
  const auto ready = stateResult();
  if (ready != WriteResult::Ok) return ready;
  if (observedExitCode < 0 || observedExitCode > 255) return WriteResult::InvalidArgument;
  if (transport_exhausted_) return WriteResult::OutputLimit;
  const auto finished = finishStreams();
  if (finished != WriteResult::Ok) return finished;
  return writeFrame(envelope("done", events_written_ + 1) +
                    ",\"exitCode\":" + std::to_string(observedExitCode) +
                    ",\"outputTruncated\":" + boolean(output_truncated_) + "}\n", true);
}

WriteResult EventWriter::error(ErrorCode code, std::string_view diagnostic,
                               int observedExitCode) {
  const auto ready = stateResult();
  if (ready != WriteResult::Ok) return ready;
  const char* name = errorName(code);
  if (name == nullptr || observedExitCode < 1 || observedExitCode > 255)
    return WriteResult::InvalidArgument;
  const auto finished = finishStreams();
  if (finished == WriteResult::IoError) return finished;
  if (transport_exhausted_ && code != ErrorCode::OutputLimit)
    return WriteResult::OutputLimit;

  const std::string prefix = envelope("error", events_written_ + 1) +
      ",\"code\":\"" + name + "\",\"text\":\"";
  const std::string suffix = "\",\"exitCode\":" + std::to_string(observedExitCode) +
      ",\"outputTruncated\":";
  const auto capacity = std::min(limits_.eventLineBytes,
                                 kMaxWireBytes - wire_bytes_written_);
  const auto overhead = prefix.size() + suffix.size() + std::string_view("false}\n").size();
  // Every nonterminal write reserved this empty terminal. Diagnostics can use
  // only the remaining space, retaining a scalar prefix even after wire limits.
  if (overhead > capacity) return WriteResult::OutputLimit;
  std::string text;
  std::size_t escaped_bytes = 0;
  bool diagnostic_closed = retention_closed_;
  IncrementalUtf8Decoder decoder;
  const IncrementalUtf8Decoder::ScalarSink scalar = [&](std::string_view value) {
    const auto size = escapedSize(value);
    if (diagnostic_closed || value.size() > kMaxTextBytes - text.size() ||
        value.size() > limits_.retainedOutputBytes - retained_text_bytes_ ||
        size > capacity - overhead - escaped_bytes) {
      diagnostic_closed = true;
      output_truncated_ = true;
      return true;
    }
    text.append(value);
    escaped_bytes += size;
    retained_text_bytes_ += value.size();
    return true;
  };
  decoder.feed(diagnostic, scalar);
  decoder.finish(scalar);
  return writeFrame(prefix + escape(text) + suffix + boolean(output_truncated_) + "}\n", true);
}

}  // namespace qfli::toolchain
