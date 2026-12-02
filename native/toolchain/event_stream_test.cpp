#include "event_stream.h"

#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

using namespace qfli::toolchain;

#define REQUIRE(condition)                                                    \
  do {                                                                        \
    if (!(condition)) {                                                       \
      throw std::runtime_error(std::string(__FILE__) + ":" +                    \
                               std::to_string(__LINE__) + ": " #condition);    \
    }                                                                         \
  } while (false)

const std::string kSession = "0123456789abcdef0123456789abcdef";
const std::string kDigest(64, 'a');
const std::string kReplacement = "\xef\xbf\xbd";

TrustedSession session() {
  return {kSession, {"com.azurekiln.qfli.go.toolchain", "9007199254740993",
                    AndroidAbi::Arm64V8a, kDigest}};
}

std::string prefix(std::size_t sequence) {
  return "{\"protocol\":\"qfli-toolchain/1\",\"sessionId\":\"" + kSession +
      "\",\"seq\":" + std::to_string(sequence) + ",\"event\":";
}

bool contains(const std::string& text, std::string_view value) {
  return text.find(value) != std::string::npos;
}

// Independent strict UTF-8 check on serialized/decoded test output. This does
// not call the production replacement decoder to validate its own result.
bool validUtf8(std::string_view text) {
  for (std::size_t i = 0; i < text.size();) {
    const auto lead = static_cast<unsigned char>(text[i++]);
    if (lead < 0x80) continue;
    std::uint32_t point = 0;
    std::uint32_t minimum = 0;
    int remaining = 0;
    if (lead >= 0xc2 && lead <= 0xdf) {
      point = lead & 0x1f; minimum = 0x80; remaining = 1;
    } else if (lead >= 0xe0 && lead <= 0xef) {
      point = lead & 0x0f; minimum = 0x800; remaining = 2;
    } else if (lead >= 0xf0 && lead <= 0xf4) {
      point = lead & 0x07; minimum = 0x10000; remaining = 3;
    } else {
      return false;
    }
    while (remaining-- > 0) {
      if (i == text.size()) return false;
      const auto byte = static_cast<unsigned char>(text[i++]);
      if ((byte & 0xc0) != 0x80) return false;
      point = (point << 6) | (byte & 0x3f);
    }
    if (point < minimum || point > 0x10ffff ||
        (point >= 0xd800 && point <= 0xdfff)) return false;
  }
  return true;
}

int hexDigit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  throw std::runtime_error("invalid JSON hex escape");
}

// Read only the text string used by this suite. Unicode escapes are expected
// only for ASCII controls; multibyte output remains UTF-8 on the wire.
std::string textOf(const std::string& frame) {
  constexpr std::string_view marker = "\"text\":\"";
  const auto start = frame.find(marker);
  REQUIRE(start != std::string::npos);
  std::string result;
  for (std::size_t i = start + marker.size(); i < frame.size(); ++i) {
    const char c = frame[i];
    if (c == '"') return result;
    REQUIRE(static_cast<unsigned char>(c) >= 0x20);
    if (c != '\\') {
      result += c;
      continue;
    }
    REQUIRE(++i < frame.size());
    switch (frame[i]) {
      case '"': result += '"'; break;
      case '\\': result += '\\'; break;
      case '/': result += '/'; break;
      case 'b': result += '\b'; break;
      case 'f': result += '\f'; break;
      case 'n': result += '\n'; break;
      case 'r': result += '\r'; break;
      case 't': result += '\t'; break;
      case 'u': {
        REQUIRE(i + 4 < frame.size());
        int value = 0;
        for (int j = 0; j < 4; ++j) value = value * 16 + hexDigit(frame[++i]);
        REQUIRE(value < 0x20);
        result += static_cast<char>(value);
        break;
      }
      default: throw std::runtime_error("invalid JSON escape");
    }
  }
  throw std::runtime_error("unterminated JSON string");
}

struct Capture {
  std::vector<std::string> frames;
  EventWriter writer;
  explicit Capture(EventLimits limits = {})
      : writer(session(), limits, [this](std::string_view frame) {
          frames.emplace_back(frame);
          return true;
        }) {}

  std::string output(std::string_view event) const {
    std::string joined;
    for (const auto& frame : frames) {
      if (contains(frame, "\"event\":\"" + std::string(event) + "\""))
        joined += textOf(frame);
    }
    return joined;
  }

  void verify(std::size_t frame_limit = EventWriter::kMaxFrameBytes) const {
    REQUIRE(!frames.empty());
    REQUIRE(contains(frames.front(), "\"event\":\"accepted\""));
    std::size_t wire = 0;
    std::size_t terminals = 0;
    for (std::size_t i = 0; i < frames.size(); ++i) {
      const auto& frame = frames[i];
      REQUIRE(frame.size() <= frame_limit);
      REQUIRE(frame.rfind(prefix(i + 1), 0) == 0);
      REQUIRE(frame.back() == '\n');
      REQUIRE(frame.find('\n') == frame.size() - 1);
      REQUIRE(validUtf8(frame));
      if (contains(frame, "\"text\":")) {
        const auto text = textOf(frame);
        REQUIRE(text.size() <= EventWriter::kMaxTextBytes);
        REQUIRE(validUtf8(text));
      }
      if (contains(frame, "\"event\":\"done\"") ||
          contains(frame, "\"event\":\"error\"")) {
        ++terminals;
        REQUIRE(i + 1 == frames.size());
      }
      wire += frame.size();
    }
    REQUIRE(terminals == (writer.terminalWritten() ? 1u : 0u));
    REQUIRE(frames.size() == writer.eventsWritten());
    REQUIRE(wire == writer.wireBytesWritten());
    REQUIRE(frames.size() <= EventWriter::kMaxEvents);
    REQUIRE(wire <= EventWriter::kMaxWireBytes);
  }
};

void testAcceptedEscapingAndLifecycle() {
  Capture capture;
  auto& writer = capture.writer;
  REQUIRE(writer.feed(ProgramStream::Stdout, "early") == WriteResult::InvalidState);
  REQUIRE(writer.done(0) == WriteResult::InvalidState);
  REQUIRE(capture.frames.empty());
  REQUIRE(writer.accept() == WriteResult::Ok);
  REQUIRE(capture.frames[0] == prefix(1) +
          "\"accepted\",\"lease\":{\"packageName\":\"com.azurekiln.qfli.go.toolchain\","
          "\"longVersionCode\":\"9007199254740993\",\"abi\":\"arm64-v8a\","
          "\"manifestSha256\":\"" + kDigest + "\"}}\n");
  REQUIRE(writer.accept() == WriteResult::InvalidState);
  std::string input = "line\n\"\\\t\r\b\f";
  input.push_back('\0'); input.push_back('\x01'); input.push_back('\x1f');
  REQUIRE(writer.feed(ProgramStream::Stdout, input) == WriteResult::Ok);
  REQUIRE(capture.frames[1] == prefix(2) +
          "\"stdout\",\"text\":\"line\\n\\\"\\\\\\t\\r\\b\\f\\u0000\\u0001\\u001f\"}\n");
  REQUIRE(capture.output("stdout") == input);
  REQUIRE(writer.feed(ProgramStream::Stderr, "err") == WriteResult::Ok);
  REQUIRE(writer.finishStream(ProgramStream::Stderr) == WriteResult::Ok);
  REQUIRE(writer.finishStream(ProgramStream::Stderr) == WriteResult::InvalidState);
  REQUIRE(writer.feed(ProgramStream::Stderr, "late") == WriteResult::InvalidState);
  REQUIRE(writer.done(42) == WriteResult::Ok);
  REQUIRE(capture.frames.back() == prefix(4) +
          "\"done\",\"exitCode\":42,\"outputTruncated\":false}\n");
  REQUIRE(writer.terminalWritten());
  REQUIRE(writer.done(0) == WriteResult::InvalidState);
  REQUIRE(writer.error(ErrorCode::Internal, "late", 1) == WriteResult::InvalidState);
  REQUIRE(writer.feed(ProgramStream::Stdout, "late") == WriteResult::InvalidState);
  REQUIRE(writer.finishStream(ProgramStream::Stdout) == WriteResult::InvalidState);
  capture.verify();
}

void testIncrementalUtf8Corpus() {
  const auto r = kReplacement;
  const std::vector<std::pair<std::string, std::string>> corpus = {
      {"ASCII", "ASCII"},
      {std::string("\0", 1), std::string("\0", 1)},
      {"\xc2\x80\xdf\xbf", "\xc2\x80\xdf\xbf"},
      {"\xe0\xa0\x80\xed\x9f\xbf\xee\x80\x80", "\xe0\xa0\x80\xed\x9f\xbf\xee\x80\x80"},
      {"\xf0\x90\x80\x80\xf4\x8f\xbf\xbf", "\xf0\x90\x80\x80\xf4\x8f\xbf\xbf"},
      {"\xc0\xaf", r + r}, {"\xe0\x80\xaf", r + r + r},
      {"\xed\xa0\x80", r + r + r}, {"\xf0\x80\x80\x80", r + r + r + r},
      {"\xf4\x90\x80\x80", r + r + r + r}, {"\xf5\x80\x80\x80", r + r + r + r},
      {"\x80\xbf", r + r}, {"\xff\xfe", r + r},
      {"\xe2\x82", r}, {"\xe2\x82Z", r + "Z"},
      {"\xe2(\xa1", r + "(" + r}, {"\xf0\x9f\x92", r},
      {"\xe2\xc2\xa2", r + "\xc2\xa2"},
  };
  for (const auto& item : corpus) {
    for (std::size_t split = 0; split <= item.first.size(); ++split) {
      IncrementalUtf8Decoder decoder;
      std::string output;
      const auto sink = [&](std::string_view scalar) {
        REQUIRE(scalar.size() >= 1 && scalar.size() <= 4);
        REQUIRE(validUtf8(scalar));
        output.append(scalar);
        return true;
      };
      REQUIRE(decoder.feed(std::string_view(item.first).substr(0, split), sink));
      REQUIRE(decoder.feed(std::string_view(item.first).substr(split), sink));
      REQUIRE(decoder.finish(sink));
      REQUIRE(decoder.finish(sink));
      REQUIRE(output == item.second);
    }
    IncrementalUtf8Decoder decoder;
    std::string output;
    const auto sink = [&](std::string_view scalar) { output.append(scalar); return true; };
    for (std::size_t i = 0; i < item.first.size(); ++i)
      REQUIRE(decoder.feed(std::string_view(item.first).substr(i, 1), sink));
    REQUIRE(decoder.finish(sink));
    REQUIRE(output == item.second);
  }
  IncrementalUtf8Decoder decoder;
  int calls = 0;
  REQUIRE(!decoder.feed("abc", [&](std::string_view) { ++calls; return false; }));
  REQUIRE(calls == 1);
}

void testIndependentStreamsAndEof() {
  Capture capture;
  auto& writer = capture.writer;
  REQUIRE(writer.accept() == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stdout, "\xe2") == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stderr, "\xf0\x9f") == WriteResult::Ok);
  REQUIRE(capture.frames.size() == 1);
  REQUIRE(writer.feed(ProgramStream::Stdout, "\x82\xac") == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stderr, "\x98\x80") == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stdout, "\xe2\x82") == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stderr, "\xf0") == WriteResult::Ok);
  REQUIRE(writer.done(0) == WriteResult::Ok);
  REQUIRE(capture.output("stdout") == "\xe2\x82\xac" + kReplacement);
  REQUIRE(capture.output("stderr") == "\xf0\x9f\x98\x80" + kReplacement);
  REQUIRE(contains(capture.frames[1], "\"event\":\"stdout\""));
  REQUIRE(contains(capture.frames[2], "\"event\":\"stderr\""));
  REQUIRE(!writer.outputTruncated());
  capture.verify();
}

void testChunkAndFrameBoundaries() {
  const std::string input = std::string(4095, 'a') + "\xf0\x9f\x98\x80" +
      std::string(4092, 'b') + "\xe2\x82\xac";
  Capture capture;
  REQUIRE(capture.writer.accept() == WriteResult::Ok);
  REQUIRE(capture.writer.feed(ProgramStream::Stdout, input) == WriteResult::Ok);
  REQUIRE(capture.writer.done(0) == WriteResult::Ok);
  REQUIRE(textOf(capture.frames[1]).size() == 4095);
  REQUIRE(textOf(capture.frames[2]).size() == 4096);
  REQUIRE(capture.output("stdout") == input);
  capture.verify();

  Capture small({1024, 131072});
  const std::string controls = std::string(600, '\0') + input;
  REQUIRE(small.writer.accept() == WriteResult::Ok);
  REQUIRE(small.writer.feed(ProgramStream::Stdout, controls) == WriteResult::Ok);
  REQUIRE(small.writer.done(0) == WriteResult::Ok);
  REQUIRE(small.output("stdout") == controls);
  REQUIRE(!small.writer.outputTruncated());
  REQUIRE(small.frames.size() > capture.frames.size());
  small.verify(1024);
}

void testCombinedRetentionAndDrain() {
  Capture capture({65536, 1024});
  auto& writer = capture.writer;
  REQUIRE(writer.accept() == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stdout, std::string(1022, 'x')) == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stderr, "\xe2\x82\xac") == WriteResult::Ok);
  REQUIRE(writer.outputTruncated());
  REQUIRE(writer.retainedTextBytes() == 1022);
  const auto before = capture.frames.size();
  REQUIRE(writer.feed(ProgramStream::Stdout, "ab") == WriteResult::Ok);
  REQUIRE(writer.feed(ProgramStream::Stderr, std::string(100000, '\xff')) == WriteResult::Ok);
  REQUIRE(capture.frames.size() == before);
  REQUIRE(writer.error(ErrorCode::RunFailed, "later diagnostic", 9) == WriteResult::Ok);
  REQUIRE(textOf(capture.frames.back()).empty());
  REQUIRE(capture.output("stdout") == std::string(1022, 'x'));
  REQUIRE(capture.output("stderr").empty());
  REQUIRE(contains(capture.frames.back(), "\"outputTruncated\":true"));
  capture.verify();

  Capture diagnostic({65536, 1024});
  REQUIRE(diagnostic.writer.accept() == WriteResult::Ok);
  REQUIRE(diagnostic.writer.feed(ProgramStream::Stdout, std::string(600, 'a')) == WriteResult::Ok);
  REQUIRE(diagnostic.writer.feed(ProgramStream::Stderr, std::string(420, 'b')) == WriteResult::Ok);
  REQUIRE(diagnostic.writer.error(ErrorCode::Internal, "\xe2\x82\xac" "AB", 2) == WriteResult::Ok);
  REQUIRE(textOf(diagnostic.frames.back()) == "\xe2\x82\xac" "A");
  REQUIRE(diagnostic.writer.retainedTextBytes() == 1024);
  REQUIRE(diagnostic.writer.outputTruncated());
  diagnostic.verify();

  Capture exact({65536, 1024});
  REQUIRE(exact.writer.accept() == WriteResult::Ok);
  REQUIRE(exact.writer.feed(ProgramStream::Stdout, std::string(1024, 'a')) == WriteResult::Ok);
  REQUIRE(exact.writer.done(0) == WriteResult::Ok);
  REQUIRE(!exact.writer.outputTruncated());
  exact.verify();
}

void testErrorDiagnosticLimitsAndExitCodes() {
  Capture capture({1024, 131072});
  REQUIRE(capture.writer.accept() == WriteResult::Ok);
  REQUIRE(capture.writer.done(-1) == WriteResult::InvalidArgument);
  REQUIRE(capture.writer.done(256) == WriteResult::InvalidArgument);
  REQUIRE(capture.writer.error(ErrorCode::Internal, "bad", 0) == WriteResult::InvalidArgument);
  REQUIRE(capture.writer.error(static_cast<ErrorCode>(1000), "bad", 1) == WriteResult::InvalidArgument);
  REQUIRE(capture.frames.size() == 1);
  REQUIRE(capture.writer.error(ErrorCode::RunFailed, std::string(10000, '\0'), 7) == WriteResult::Ok);
  REQUIRE(contains(capture.frames.back(), "\"code\":\"run_failed\""));
  REQUIRE(contains(capture.frames.back(), "\"exitCode\":7"));
  REQUIRE(capture.writer.outputTruncated());
  REQUIRE(capture.writer.retainedTextBytes() == textOf(capture.frames.back()).size());
  REQUIRE(!textOf(capture.frames.back()).empty());
  capture.verify(1024);

  Capture malformed;
  REQUIRE(malformed.writer.accept() == WriteResult::Ok);
  REQUIRE(malformed.writer.error(ErrorCode::ProtocolError, "\xff\xe2\x82", 255) == WriteResult::Ok);
  REQUIRE(textOf(malformed.frames.back()) == kReplacement + kReplacement);
  REQUIRE(!malformed.writer.outputTruncated());
  malformed.verify();

  const std::vector<std::pair<ErrorCode, std::string>> codes = {
      {ErrorCode::BadRequest, "bad_request"}, {ErrorCode::UnsupportedAction, "unsupported_action"},
      {ErrorCode::UnsupportedLanguage, "unsupported_language"}, {ErrorCode::ManifestInvalid, "manifest_invalid"},
      {ErrorCode::SignatureMismatch, "signature_mismatch"}, {ErrorCode::PackageChanged, "package_changed"},
      {ErrorCode::AbiUnsupported, "abi_unsupported"}, {ErrorCode::ToolchainUnavailable, "toolchain_unavailable"},
      {ErrorCode::Busy, "busy"}, {ErrorCode::PayloadTooLarge, "payload_too_large"},
      {ErrorCode::PayloadIntegrity, "payload_integrity"}, {ErrorCode::InsufficientSpace, "insufficient_space"},
      {ErrorCode::CompileFailed, "compile_failed"}, {ErrorCode::RunFailed, "run_failed"},
      {ErrorCode::OutputLimit, "output_limit"}, {ErrorCode::ProtocolError, "protocol_error"},
      {ErrorCode::Timeout, "timeout"}, {ErrorCode::Cancelled, "cancelled"}, {ErrorCode::Internal, "internal"},
  };
  for (const auto& code : codes) {
    Capture item;
    REQUIRE(item.writer.accept() == WriteResult::Ok);
    REQUIRE(item.writer.error(code.first, "reason", 130) == WriteResult::Ok);
    REQUIRE(contains(item.frames.back(), "\"code\":\"" + code.second + "\""));
    REQUIRE(contains(item.frames.back(), "\"exitCode\":130"));
    item.verify();
  }
}

void testSinkFailures() {
  for (int fail_at : {1, 2, 3}) {
    int attempts = 0;
    std::string actual_wire;
    EventWriter writer(session(), {}, [&](std::string_view frame) {
      ++attempts;
      if (attempts == fail_at) {
        actual_wire.append(frame.substr(0, 5));  // Simulated partial write.
        return false;
      }
      actual_wire.append(frame);
      return true;
    });
    const auto accepted = writer.accept();
    if (fail_at == 1) {
      REQUIRE(accepted == WriteResult::IoError);
    } else {
      REQUIRE(accepted == WriteResult::Ok);
      const auto fed = writer.feed(ProgramStream::Stdout, "text");
      if (fail_at == 2) REQUIRE(fed == WriteResult::IoError);
      else {
        REQUIRE(fed == WriteResult::Ok);
        REQUIRE(writer.done(0) == WriteResult::IoError);
      }
    }
    REQUIRE(writer.ioFailed());
    REQUIRE(!writer.terminalWritten());
    REQUIRE(writer.eventsWritten() == static_cast<std::size_t>(fail_at - 1));
    const auto bytes = actual_wire.size();
    REQUIRE(writer.feed(ProgramStream::Stderr, "late") == WriteResult::IoError);
    REQUIRE(writer.error(ErrorCode::Internal, "late", 1) == WriteResult::IoError);
    REQUIRE(writer.done(0) == WriteResult::IoError);
    REQUIRE(writer.accept() == WriteResult::IoError);
    REQUIRE(attempts == fail_at);
    REQUIRE(actual_wire.size() == bytes);
  }
  EventWriter throwing(session(), {}, [](std::string_view) -> bool {
    throw std::runtime_error("write failed");
  });
  REQUIRE(throwing.accept() == WriteResult::IoError);
  REQUIRE(throwing.ioFailed());
  REQUIRE(!throwing.terminalWritten());
}

void exhaust(Capture& capture, const std::string& chunk, bool event_limit) {
  auto& writer = capture.writer;
  REQUIRE(writer.accept() == WriteResult::Ok);
  WriteResult result = WriteResult::Ok;
  for (std::size_t i = 0; i < EventWriter::kMaxEvents + 1; ++i) {
    result = writer.feed(ProgramStream::Stdout, chunk);
    if (result != WriteResult::Ok) break;
  }
  REQUIRE(result == WriteResult::OutputLimit);
  REQUIRE(writer.transportExhausted());
  REQUIRE(writer.outputTruncated());
  REQUIRE(writer.retainedTextBytes() < EventWriter::kMaxRetainedBytes);
  if (event_limit) REQUIRE(writer.eventsWritten() == EventWriter::kMaxEvents - 1);
  else REQUIRE(writer.eventsWritten() < EventWriter::kMaxEvents - 1);
  const auto before = capture.frames.size();
  REQUIRE(writer.feed(ProgramStream::Stderr, "drain") == WriteResult::OutputLimit);
  REQUIRE(writer.done(0) == WriteResult::OutputLimit);
  REQUIRE(writer.done(99) == WriteResult::OutputLimit);
  REQUIRE(writer.error(ErrorCode::Internal, "wrong failure", 1) == WriteResult::OutputLimit);
  REQUIRE(capture.frames.size() == before);
  REQUIRE(!writer.terminalWritten());
  REQUIRE(writer.error(ErrorCode::OutputLimit, std::string(4096, '\0'), 2) == WriteResult::Ok);
  REQUIRE(contains(capture.frames.back(), "\"code\":\"output_limit\""));
  REQUIRE(contains(capture.frames.back(), "\"exitCode\":2"));
  REQUIRE(writer.terminalWritten());
  REQUIRE(writer.done(0) == WriteResult::InvalidState);
  capture.verify();
}

void testWireAndEventExhaustion() {
  Capture events;
  exhaust(events, "a", true);
  Capture wire;
  exhaust(wire, std::string(16, '\0'), false);

  // EOF replacement itself can exhaust the stream allowance. A failed done
  // must still leave one slot for the supervisor's observed output_limit exit.
  Capture eof;
  REQUIRE(eof.writer.accept() == WriteResult::Ok);
  for (std::size_t i = 0; i < EventWriter::kMaxEvents - 3; ++i)
    REQUIRE(eof.writer.feed(ProgramStream::Stdout, "a") == WriteResult::Ok);
  REQUIRE(eof.writer.feed(ProgramStream::Stdout, "\xe2") == WriteResult::Ok);
  REQUIRE(eof.writer.feed(ProgramStream::Stderr, "\xf0") == WriteResult::Ok);
  REQUIRE(eof.writer.done(0) == WriteResult::OutputLimit);
  REQUIRE(!eof.writer.terminalWritten());
  REQUIRE(eof.writer.eventsWritten() == EventWriter::kMaxEvents - 1);
  REQUIRE(eof.writer.error(ErrorCode::OutputLimit, "", 2) == WriteResult::Ok);
  REQUIRE(eof.writer.eventsWritten() == EventWriter::kMaxEvents);
  eof.verify();
}

void testLimitNegotiationAndTrustedEnvelopeBounds() {
  for (const EventLimits limits : {EventLimits{1023, 131072}, EventLimits{65536, 1023}}) {
    Capture capture(limits);
    REQUIRE(capture.writer.accept() == WriteResult::InvalidLimits);
    REQUIRE(capture.frames.empty());
  }
  Capture capped({1000000, 1000000});
  REQUIRE(capped.writer.accept() == WriteResult::Ok);
  REQUIRE(capped.writer.feed(ProgramStream::Stdout, std::string(131073, 'a')) == WriteResult::Ok);
  REQUIRE(capped.writer.retainedTextBytes() == EventWriter::kMaxRetainedBytes);
  REQUIRE(capped.writer.outputTruncated());
  REQUIRE(capped.writer.done(0) == WriteResult::Ok);
  capped.verify();

  auto oversized = session();
  oversized.sessionId = std::string(65537, 'a');
  int attempts = 0;
  EventWriter bounded(std::move(oversized), {}, [&](std::string_view) { ++attempts; return true; });
  REQUIRE(bounded.accept() == WriteResult::InvalidArgument);
  REQUIRE(attempts == 0);
  EventWriter no_sink(session(), {}, {});
  REQUIRE(no_sink.accept() == WriteResult::InvalidArgument);

  auto x64 = session();
  x64.lease.abi = AndroidAbi::X86_64;
  std::string first;
  EventWriter other_abi(std::move(x64), {}, [&](std::string_view frame) { first = frame; return true; });
  REQUIRE(other_abi.accept() == WriteResult::Ok);
  REQUIRE(contains(first, "\"abi\":\"x86_64\""));
}

}  // namespace

int main() {
  const std::vector<std::pair<const char*, void (*)()>> tests = {
      {"accepted, escaping and lifecycle", testAcceptedEscapingAndLifecycle},
      {"incremental UTF-8 corpus", testIncrementalUtf8Corpus},
      {"independent streams and EOF", testIndependentStreamsAndEof},
      {"chunk and frame boundaries", testChunkAndFrameBoundaries},
      {"combined retention and continued drain", testCombinedRetentionAndDrain},
      {"diagnostics and exit codes", testErrorDiagnosticLimitsAndExitCodes},
      {"sink failures", testSinkFailures},
      {"wire and event exhaustion", testWireAndEventExhaustion},
      {"effective limits and trusted envelope bounds", testLimitNegotiationAndTrustedEnvelopeBounds},
  };
  std::size_t failed = 0;
  for (const auto& test : tests) {
    try {
      test.second();
      std::cout << "PASS " << test.first << '\n';
    } catch (const std::exception& error) {
      ++failed;
      std::cerr << "FAIL " << test.first << ": " << error.what() << '\n';
    }
  }
  std::cout << tests.size() - failed << " passed, " << failed << " failed\n";
  return failed == 0 ? 0 : 1;
}
