#include "request.h"

#include <algorithm>
#include <cerrno>
#include <fcntl.h>
#include <initializer_list>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>

namespace qfli::toolchain {
namespace detail {

enum class JsonKind { Null, Boolean, Number, String, Array, Object };
struct JsonValue {
  JsonKind kind = JsonKind::Null;
  bool boolean = false;
  std::string text;
  std::vector<JsonValue> items;
  std::vector<std::pair<std::string, JsonValue>> fields;

  const JsonValue* field(std::string_view name) const {
    for (const auto& pair : fields) if (pair.first == name) return &pair.second;
    return nullptr;
  }
};

struct RequestDocument { JsonValue root; };

}  // namespace detail
namespace {

using detail::JsonKind;
using detail::JsonValue;

#if defined(__aarch64__) && defined(__LP64__)
constexpr std::string_view kCompiledAbi = "arm64-v8a";
#elif defined(__x86_64__) && defined(__LP64__)
constexpr std::string_view kCompiledAbi = "x86_64";
#else
constexpr std::string_view kCompiledAbi = {};
#endif

bool validUtf8(std::string_view text) {
  for (std::size_t i = 0; i < text.size();) {
    const auto lead = static_cast<unsigned char>(text[i++]);
    if (lead < 0x80) continue;
    std::uint32_t value = 0;
    std::uint32_t minimum = 0;
    int count = 0;
    if (lead >= 0xc2 && lead <= 0xdf) {
      value = lead & 0x1f; minimum = 0x80; count = 1;
    } else if (lead >= 0xe0 && lead <= 0xef) {
      value = lead & 0x0f; minimum = 0x800; count = 2;
    } else if (lead >= 0xf0 && lead <= 0xf4) {
      value = lead & 0x07; minimum = 0x10000; count = 3;
    } else return false;
    while (count-- > 0) {
      if (i == text.size()) return false;
      const auto byte = static_cast<unsigned char>(text[i++]);
      if ((byte & 0xc0) != 0x80) return false;
      value = (value << 6) | (byte & 0x3f);
    }
    if (value < minimum || value > 0x10ffff ||
        (value >= 0xd800 && value <= 0xdfff)) return false;
  }
  return true;
}

void appendCodepoint(std::string& text, std::uint32_t point) {
  if (point <= 0x7f) text.push_back(static_cast<char>(point));
  else if (point <= 0x7ff) {
    text.push_back(static_cast<char>(0xc0 | (point >> 6)));
    text.push_back(static_cast<char>(0x80 | (point & 0x3f)));
  } else if (point <= 0xffff) {
    text.push_back(static_cast<char>(0xe0 | (point >> 12)));
    text.push_back(static_cast<char>(0x80 | ((point >> 6) & 0x3f)));
    text.push_back(static_cast<char>(0x80 | (point & 0x3f)));
  } else {
    text.push_back(static_cast<char>(0xf0 | (point >> 18)));
    text.push_back(static_cast<char>(0x80 | ((point >> 12) & 0x3f)));
    text.push_back(static_cast<char>(0x80 | ((point >> 6) & 0x3f)));
    text.push_back(static_cast<char>(0x80 | (point & 0x3f)));
  }
}

class JsonParser {
 public:
  explicit JsonParser(std::string_view text) : text_(text) {}
  bool parse(JsonValue& value) {
    if (!validUtf8(text_) || !parseValue(value, 0)) return false;
    whitespace();
    return offset_ == text_.size();
  }

 private:
  static constexpr std::size_t kMaxDepth = 16;
  static constexpr std::size_t kMaxNodes = 8192;
  bool take(char expected) {
    if (offset_ == text_.size() || text_[offset_] != expected) return false;
    ++offset_;
    return true;
  }
  void whitespace() {
    while (offset_ < text_.size() &&
           (text_[offset_] == ' ' || text_[offset_] == '\t' ||
            text_[offset_] == '\r' || text_[offset_] == '\n')) ++offset_;
  }
  bool hex4(std::uint32_t& result) {
    result = 0;
    for (int i = 0; i < 4; ++i) {
      if (offset_ == text_.size()) return false;
      const char c = text_[offset_++];
      unsigned value = 0;
      if (c >= '0' && c <= '9') value = c - '0';
      else if (c >= 'a' && c <= 'f') value = c - 'a' + 10;
      else if (c >= 'A' && c <= 'F') value = c - 'A' + 10;
      else return false;
      result = (result << 4) | value;
    }
    return true;
  }
  bool string(std::string& result) {
    if (!take('"')) return false;
    while (offset_ < text_.size()) {
      const auto c = static_cast<unsigned char>(text_[offset_++]);
      if (c == '"') return true;
      if (c < 0x20) return false;
      if (c != '\\') { result.push_back(static_cast<char>(c)); continue; }
      if (offset_ == text_.size()) return false;
      switch (text_[offset_++]) {
        case '"': result.push_back('"'); break;
        case '\\': result.push_back('\\'); break;
        case '/': result.push_back('/'); break;
        case 'b': result.push_back('\b'); break;
        case 'f': result.push_back('\f'); break;
        case 'n': result.push_back('\n'); break;
        case 'r': result.push_back('\r'); break;
        case 't': result.push_back('\t'); break;
        case 'u': {
          std::uint32_t point = 0;
          if (!hex4(point)) return false;
          if (point >= 0xd800 && point <= 0xdbff) {
            std::uint32_t low = 0;
            if (!take('\\') || !take('u') || !hex4(low) ||
                low < 0xdc00 || low > 0xdfff) return false;
            point = 0x10000 + ((point - 0xd800) << 10) + low - 0xdc00;
          } else if (point >= 0xdc00 && point <= 0xdfff) return false;
          appendCodepoint(result, point);
          break;
        }
        default: return false;
      }
    }
    return false;
  }
  bool digits() {
    const auto begin = offset_;
    while (offset_ < text_.size() && text_[offset_] >= '0' && text_[offset_] <= '9')
      ++offset_;
    return offset_ != begin;
  }
  bool number(std::string& result) {
    const auto begin = offset_;
    take('-');
    if (!take('0')) {
      if (offset_ == text_.size() || text_[offset_] < '1' || text_[offset_] > '9')
        return false;
      digits();
    }
    if (take('.') && !digits()) return false;
    if (take('e') || take('E')) {
      if (!take('+')) take('-');
      if (!digits()) return false;
    }
    result = std::string(text_.substr(begin, offset_ - begin));
    return true;
  }
  bool literal(std::string_view token) {
    if (text_.substr(offset_, token.size()) != token) return false;
    offset_ += token.size();
    return true;
  }
  bool parseValue(JsonValue& value, std::size_t depth) {
    if (depth > kMaxDepth || ++nodes_ > kMaxNodes) return false;
    whitespace();
    if (offset_ == text_.size()) return false;
    switch (text_[offset_]) {
      case '"': value.kind = JsonKind::String; return string(value.text);
      case 'n': value.kind = JsonKind::Null; return literal("null");
      case 't': value.kind = JsonKind::Boolean; value.boolean = true; return literal("true");
      case 'f': value.kind = JsonKind::Boolean; return literal("false");
      case '[': {
        ++offset_;
        value.kind = JsonKind::Array;
        whitespace();
        if (take(']')) return true;
        do {
          JsonValue item;
          if (!parseValue(item, depth + 1)) return false;
          value.items.push_back(std::move(item));
          whitespace();
          if (take(']')) return true;
        } while (take(','));
        return false;
      }
      case '{': {
        ++offset_;
        value.kind = JsonKind::Object;
        whitespace();
        if (take('}')) return true;
        do {
          whitespace();
          std::string key;
          if (!string(key) || value.field(key) != nullptr) return false;
          whitespace();
          if (!take(':')) return false;
          JsonValue item;
          if (!parseValue(item, depth + 1)) return false;
          value.fields.emplace_back(std::move(key), std::move(item));
          whitespace();
          if (take('}')) return true;
        } while (take(','));
        return false;
      }
      default: value.kind = JsonKind::Number; return number(value.text);
    }
  }
  std::string_view text_;
  std::size_t offset_ = 0;
  std::size_t nodes_ = 0;
};

bool exactKeys(const JsonValue& object,
               std::initializer_list<std::string_view> allowed, bool all_required) {
  if (object.kind != JsonKind::Object) return false;
  if (all_required && object.fields.size() != allowed.size()) return false;
  for (const auto& pair : object.fields)
    if (std::find(allowed.begin(), allowed.end(), pair.first) == allowed.end()) return false;
  return true;
}

const std::string* stringField(const JsonValue& object, std::string_view name) {
  const auto* value = object.field(name);
  return value != nullptr && value->kind == JsonKind::String ? &value->text : nullptr;
}

bool lowerHex(std::string_view text, std::size_t size) {
  return text.size() == size && std::all_of(text.begin(), text.end(), [](char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
  });
}

bool decimal(std::string_view text) {
  return !text.empty() && std::all_of(text.begin(), text.end(), [](char c) {
    return c >= '0' && c <= '9';
  });
}

bool longVersionCode(std::string_view text) {
  constexpr std::string_view maximum = "9223372036854775807";
  return decimal(text) && text.front() != '0' && text.size() <= maximum.size() &&
      (text.size() < maximum.size() || text <= maximum);
}

bool packageName(std::string_view text) {
  if (text.size() < 3 || text.size() > 223) return false;
  bool first = true;
  bool dot = false;
  for (char c : text) {
    const bool letter = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
    if (first) {
      if (!letter) return false;
      first = false;
    } else if (c == '.') {
      first = true;
      dot = true;
    } else if (!letter && !(c >= '0' && c <= '9') && c != '_') return false;
  }
  return !first && dot;
}

bool boundedInteger(const JsonValue* value, std::uint32_t maximum,
                    std::uint32_t& result) {
  if (value == nullptr || value->kind != JsonKind::Number || !decimal(value->text)) return false;
  result = 0;
  for (char c : value->text) {
    const auto digit = static_cast<std::uint32_t>(c - '0');
    if (digit > maximum || result > (maximum - digit) / 10) return false;
    result = result * 10 + digit;
  }
  return true;
}

bool pathParts(std::string_view path, bool absolute, std::size_t maximum,
               std::vector<std::string>& parts) {
  if (path.empty() || path.size() > maximum || path.find('\0') != std::string_view::npos ||
      (path.front() == '/') != absolute || !validUtf8(path)) return false;
  if (absolute && path == "/") return true;
  std::size_t begin = absolute ? 1 : 0;
  while (begin < path.size()) {
    const auto end = path.find('/', begin);
    const auto part = path.substr(begin, end == std::string_view::npos ? end : end - begin);
    if (part.empty() || part == "." || part == "..") return false;
    parts.emplace_back(part);
    if (end == std::string_view::npos) return true;
    begin = end + 1;
  }
  return false;  // A trailing slash is not a canonical path.
}

bool entryParts(std::string_view path, std::vector<std::string>& parts) {
  if (std::any_of(path.begin(), path.end(), [](unsigned char c) {
        return c <= 0x1f || c == 0x7f || c == '\\' || c == ':';
      })) return false;
  return pathParts(path, false, 240, parts);
}

OwnedFd openDirectory(std::string_view path) {
  std::vector<std::string> parts;
  if (!pathParts(path, true, 4096, parts)) return {};
  // Android app-private roots have execute-only ancestors such as /data.
  // O_PATH traverses without asking to enumerate another owner's directory;
  // O_NOFOLLOW|O_DIRECTORY still rejects every symbolic-link component.
  OwnedFd directory(open("/", O_PATH | O_DIRECTORY | O_CLOEXEC));
  for (const auto& part : parts) {
    if (!directory) return {};
    directory = OwnedFd(openat(directory.get(), part.c_str(),
                               O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
  }
  if (!directory) return {};
  return OwnedFd(openat(directory.get(), ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
}

bool ownedPrivateDirectory(int fd, std::uint32_t uid) {
  struct stat metadata {};
  return fstat(fd, &metadata) == 0 && S_ISDIR(metadata.st_mode) &&
      metadata.st_uid == uid && (metadata.st_mode & 07777) == 0700;
}

OwnedFd openEntry(int project, const std::vector<std::string>& parts) {
  if (parts.empty()) return {};
  OwnedFd directory(fcntl(project, F_DUPFD_CLOEXEC, 0));
  for (std::size_t i = 0; i + 1 < parts.size(); ++i) {
    if (!directory) return {};
    directory = OwnedFd(openat(directory.get(), parts[i].c_str(),
                               O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
  }
  if (!directory) return {};
  struct stat candidate {};
  if (fstatat(directory.get(), parts.back().c_str(), &candidate, AT_SYMLINK_NOFOLLOW) != 0 ||
      !S_ISREG(candidate.st_mode)) return {};
  OwnedFd file(openat(directory.get(), parts.back().c_str(),
                      O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
  struct stat metadata {};
  if (!file || fstat(file.get(), &metadata) != 0 || !S_ISREG(metadata.st_mode) ||
      candidate.st_dev != metadata.st_dev || candidate.st_ino != metadata.st_ino) return {};
  return file;
}

RequestValidation rejected(ErrorCode code, std::string_view diagnostic) {
  return {std::nullopt, code, diagnostic};
}

}  // namespace

OwnedFd::~OwnedFd() { if (value_ >= 0) close(value_); }
OwnedFd::OwnedFd(OwnedFd&& other) noexcept : value_(std::exchange(other.value_, -1)) {}
OwnedFd& OwnedFd::operator=(OwnedFd&& other) noexcept {
  if (this != &other) {
    if (value_ >= 0) close(value_);
    value_ = std::exchange(other.value_, -1);
  }
  return *this;
}

std::optional<RequestFile> readRequestFile(std::string_view path,
                                         std::uint32_t expectedCallerUid) {
  std::vector<std::string> parts;
  if (!pathParts(path, true, 4096, parts) || parts.empty()) return std::nullopt;
  const auto split = path.rfind('/');
  auto directory = openDirectory(split == 0 ? std::string_view("/") : path.substr(0, split));
  if (!directory || !ownedPrivateDirectory(directory.get(), expectedCallerUid)) return std::nullopt;
  struct stat candidate {};
  if (fstatat(directory.get(), parts.back().c_str(), &candidate, AT_SYMLINK_NOFOLLOW) != 0 ||
      !S_ISREG(candidate.st_mode)) return std::nullopt;
  OwnedFd file(openat(directory.get(), parts.back().c_str(),
                      O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
  struct stat before {};
  if (!file || fstat(file.get(), &before) != 0 || !S_ISREG(before.st_mode) ||
      candidate.st_dev != before.st_dev || candidate.st_ino != before.st_ino ||
      before.st_uid != expectedCallerUid || (before.st_mode & 07777) != 0600 ||
      before.st_size < 0 || static_cast<std::uintmax_t>(before.st_size) > kMaxRequestBytes)
    return std::nullopt;
  std::string bytes;
  bytes.reserve(static_cast<std::size_t>(before.st_size));
  char buffer[4096];
  while (true) {
    const auto count = read(file.get(), buffer,
                            std::min(sizeof(buffer), kMaxRequestBytes + 1 - bytes.size()));
    if (count < 0) { if (errno == EINTR) continue; return std::nullopt; }
    if (count == 0) break;
    bytes.append(buffer, static_cast<std::size_t>(count));
    if (bytes.size() > kMaxRequestBytes) return std::nullopt;
  }
  struct stat after {};
  if (fstat(file.get(), &after) != 0 || before.st_size != after.st_size ||
      static_cast<std::uintmax_t>(after.st_size) != bytes.size() ||
      before.st_uid != after.st_uid || before.st_mode != after.st_mode ||
      before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
      before.st_mtim.tv_nsec != after.st_mtim.tv_nsec ||
      before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
      before.st_ctim.tv_nsec != after.st_ctim.tv_nsec) return std::nullopt;
  return RequestFile{std::move(bytes), std::move(directory)};
}

TrustedRequest::TrustedRequest(TrustedSession session,
                                std::shared_ptr<const detail::RequestDocument> document)
    : session_(std::move(session)), document_(std::move(document)) {}

std::optional<TrustedRequest> parseTrustedRequest(std::string_view bytes) {
  if (bytes.empty() || bytes.size() > kMaxRequestBytes) return std::nullopt;
  auto document = std::make_shared<detail::RequestDocument>();
  if (!JsonParser(bytes).parse(document->root)) return std::nullopt;
  const auto& root = document->root;
  if (!exactKeys(root, {"protocol", "sessionId", "action", "language", "projectRoot",
                        "entry", "outputDir", "assetsRoot", "timeoutMs", "stdinPresent",
                        "argv", "lease", "options"}, false)) return std::nullopt;
  const auto* protocol = stringField(root, "protocol");
  const auto* id = stringField(root, "sessionId");
  const auto* lease = root.field("lease");
  if (protocol == nullptr || *protocol != "qfli-toolchain/1" || id == nullptr ||
      !lowerHex(*id, 32) || lease == nullptr ||
      !exactKeys(*lease, {"packageName", "longVersionCode", "abi", "manifestSha256"}, true))
    return std::nullopt;
  const auto* package = stringField(*lease, "packageName");
  const auto* version = stringField(*lease, "longVersionCode");
  const auto* abi = stringField(*lease, "abi");
  const auto* manifest = stringField(*lease, "manifestSha256");
  if (package == nullptr || !packageName(*package) || version == nullptr || !longVersionCode(*version) ||
      abi == nullptr || kCompiledAbi.empty() || *abi != kCompiledAbi ||
      manifest == nullptr || !lowerHex(*manifest, 64)) return std::nullopt;
  return TrustedRequest({*id, {*package, *version,
      *abi == "arm64-v8a" ? AndroidAbi::Arm64V8a : AndroidAbi::X86_64, *manifest}},
      std::move(document));
}

struct RequestAccess {
  static const JsonValue& root(const TrustedRequest& trusted) {
    return trusted.document_->root;
  }
};

RequestValidation validateGoRequest(const TrustedRequest& trusted,
                                    std::uint32_t expectedCallerUid,
                                    RequestLimits limits) {
  const auto& root = RequestAccess::root(trusted);
  const auto* action = stringField(root, "action");
  const auto* language = stringField(root, "language");
  if (action == nullptr) return rejected(ErrorCode::BadRequest, "A string action is required.");
  if (*action != "run") return rejected(ErrorCode::UnsupportedAction, "Go supports source run.");
  if (language == nullptr) return rejected(ErrorCode::BadRequest, "A string language is required.");
  if (*language != "go") return rejected(ErrorCode::UnsupportedLanguage, "The language must be go.");
  if (trusted.session().lease.packageName != "com.azurekiln.qfli.go.toolchain")
    return rejected(ErrorCode::PackageChanged, "The lease names another extension.");
  const auto* project = stringField(root, "projectRoot");
  const auto* entry = stringField(root, "entry");
  const auto* output = stringField(root, "outputDir");
  const auto* assets = stringField(root, "assetsRoot");
  const auto* input = root.field("stdinPresent");
  const auto* argv = root.field("argv");
  const auto* options = root.field("options");
  if (project == nullptr || entry == nullptr || output == nullptr || assets == nullptr ||
      input == nullptr || input->kind != JsonKind::Boolean ||
      argv == nullptr || argv->kind != JsonKind::Array ||
      (options != nullptr && (options->kind != JsonKind::Object || !options->fields.empty())))
    return rejected(ErrorCode::BadRequest, "Required Go fields or options are invalid.");
  limits.argvCount = std::min<std::size_t>(limits.argvCount, 64);
  limits.argvBytes = std::min<std::size_t>(limits.argvBytes, 16384);
  limits.stdinBytes = std::min<std::size_t>(limits.stdinBytes, 1048576);
  limits.timeoutMs = std::min<std::uint32_t>(limits.timeoutMs, 120000);
  if (limits.timeoutMs < 1000) return rejected(ErrorCode::ManifestInvalid, "The timeout budget is invalid.");
  GoRequest request;
  if (!boundedInteger(root.field("timeoutMs"), limits.timeoutMs, request.timeoutMs) || request.timeoutMs < 1000)
    return rejected(ErrorCode::BadRequest, "The timeout is outside the effective budget.");
  if (argv->items.size() > limits.argvCount)
    return rejected(ErrorCode::PayloadTooLarge, "Too many program arguments.");
  std::size_t argv_bytes = 0;
  for (const auto& argument : argv->items) {
    if (argument.kind != JsonKind::String || argument.text.find('\0') != std::string::npos)
      return rejected(ErrorCode::BadRequest, "Program arguments must be strings without NUL.");
    if (argument.text.size() > 4096 || argument.text.size() > limits.argvBytes - argv_bytes)
      return rejected(ErrorCode::PayloadTooLarge, "Program arguments exceed the byte budget.");
    argv_bytes += argument.text.size();
    request.argv.push_back(argument.text);
  }
  std::vector<std::string> entry_parts;
  if (!entryParts(*entry, entry_parts) ||
      entry->size() < 3 || entry->compare(entry->size() - 3, 3, ".go") != 0)
    return rejected(ErrorCode::BadRequest, "The entry must be a canonical relative .go file.");
  request.projectDirectory = openDirectory(*project);
  request.outputDirectory = openDirectory(*output);
  request.assetsDirectory = openDirectory(*assets);
  if (!request.projectDirectory || !request.outputDirectory || !request.assetsDirectory ||
      !ownedPrivateDirectory(request.outputDirectory.get(), expectedCallerUid))
    return rejected(ErrorCode::BadRequest, "Project, output or assets directory is invalid.");
  request.entryFile = openEntry(request.projectDirectory.get(), entry_parts);
  if (!request.entryFile) return rejected(ErrorCode::BadRequest, "The entry is not a confined regular file.");
  request.projectRoot = *project;
  request.entry = *entry;
  request.outputDir = *output;
  request.assetsRoot = *assets;
  request.stdinPresent = input->boolean;
  request.stdinBytesLimit = limits.stdinBytes;
  return {std::move(request), ErrorCode::Internal, {}};
}

}  // namespace qfli::toolchain
