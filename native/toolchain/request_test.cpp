#include "request.h"

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <iostream>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
#include <vector>

namespace {

using namespace qfli::toolchain;

#define REQUIRE(condition)                                                    \
  do {                                                                        \
    if (!(condition)) throw std::runtime_error(                                \
        std::string(__FILE__) + ":" + std::to_string(__LINE__) + ": " #condition); \
  } while (false)

std::string quote(std::string_view text) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result = "\"";
  for (unsigned char c : text) {
    if (c == '"') result += "\\\"";
    else if (c == '\\') result += "\\\\";
    else if (c < 0x20) {
      result += "\\u00";
      result += hex[c >> 4]; result += hex[c & 15];
    } else result.push_back(static_cast<char>(c));
  }
  return result + "\"";
}

using Fields = std::vector<std::pair<std::string, std::string>>;
std::string object(const Fields& fields) {
  std::string value = "{";
  for (const auto& pair : fields) {
    if (value.size() > 1) value += ',';
    value += quote(pair.first) + ':' + pair.second;
  }
  return value + '}';
}

void set(Fields& fields, std::string key, std::string value) {
  for (auto& pair : fields) if (pair.first == key) { pair.second = std::move(value); return; }
  fields.emplace_back(std::move(key), std::move(value));
}

void omit(Fields& fields, std::string_view key) {
  for (auto it = fields.begin(); it != fields.end(); ++it) {
    if (it->first == key) { fields.erase(it); return; }
  }
  throw std::runtime_error("missing fixture field");
}

std::string_view compiledAbi() {
#if defined(__aarch64__) && defined(__LP64__)
  return "arm64-v8a";
#elif defined(__x86_64__) && defined(__LP64__)
  return "x86_64";
#else
  return {};
#endif
}

Fields lease() {
  return {{"packageName", quote("com.azurekiln.qfli.go.toolchain")},
          {"longVersionCode", quote("9007199254740993")},
          {"abi", quote(compiledAbi())}, {"manifestSha256", quote(std::string(64, 'a'))}};
}

Fields identity() {
  return {{"protocol", quote("qfli-toolchain/1")},
          {"sessionId", quote("0123456789abcdef0123456789abcdef")},
          {"lease", object(lease())}};
}

std::string tempDirectory() {
  const char* temp = std::getenv("RUNNER_TEMP");
  REQUIRE(temp != nullptr && temp[0] == '/');
  std::string pattern = std::string(temp) + "/qfli-request-test-XXXXXX";
  std::vector<char> bytes(pattern.begin(), pattern.end());
  bytes.push_back('\0');
  REQUIRE(mkdtemp(bytes.data()) != nullptr);
  char* canonical = realpath(bytes.data(), nullptr);
  REQUIRE(canonical != nullptr);
  std::string path(canonical);
  std::free(canonical);
  return path;
}

void directory(const std::string& path, mode_t mode = 0700) {
  REQUIRE(mkdir(path.c_str(), mode) == 0);
  REQUIRE(chmod(path.c_str(), mode) == 0);
}

void file(const std::string& path, std::string_view bytes, mode_t mode = 0600) {
  OwnedFd fd(open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode));
  REQUIRE(static_cast<bool>(fd));
  REQUIRE(fchmod(fd.get(), mode) == 0);
  std::size_t offset = 0;
  while (offset < bytes.size()) {
    const auto written = write(fd.get(), bytes.data() + offset, bytes.size() - offset);
    if (written < 0 && errno == EINTR) continue;
    REQUIRE(written > 0);
    offset += static_cast<std::size_t>(written);
  }
}

struct Fixture {
  std::string root = tempDirectory();
  std::string project = root + "/project";
  std::string output = root + "/output";
  std::string assets = root + "/assets";
  std::string session = root + "/session";
  Fixture() {
    directory(project); directory(project + "/src");
    directory(output); directory(assets); directory(session);
    file(project + "/src/main.go", "package main\nfunc main() {}\n");
  }
  Fields fields() const {
    auto value = identity();
    value.insert(value.end(), {
        {"action", quote("run")}, {"language", quote("go")},
        {"projectRoot", quote(project)}, {"entry", quote("src/main.go")},
        {"outputDir", quote(output)}, {"assetsRoot", quote(assets)},
        {"timeoutMs", "1000"}, {"stdinPresent", "false"}, {"argv", "[]"}});
    return value;
  }
};

RequestValidation semantic(const Fields& fields, RequestLimits limits = {}) {
  const auto trusted = parseTrustedRequest(object(fields));
  REQUIRE(trusted.has_value());
  return validateGoRequest(*trusted, static_cast<std::uint32_t>(getuid()), limits);
}

void testTwoPhaseTrustAndSemanticErrors() {
  Fixture fixture;
  const auto minimal = parseTrustedRequest(object(identity()));
  REQUIRE(minimal.has_value());
  REQUIRE(minimal->session().lease.longVersionCode == "9007199254740993");
  REQUIRE(minimal->session().lease.abi ==
          (compiledAbi() == "arm64-v8a" ? AndroidAbi::Arm64V8a : AndroidAbi::X86_64));
  REQUIRE(!validateGoRequest(*minimal, static_cast<std::uint32_t>(getuid())).request);

  const auto request = fixture.fields();
  auto valid = semantic(request);
  REQUIRE(valid.request.has_value());
  REQUIRE(valid.request->entry == "src/main.go");
  REQUIRE(valid.request->projectRoot == fixture.project);
  REQUIRE(valid.request->timeoutMs == 1000);
  REQUIRE(!valid.request->stdinPresent);
  REQUIRE(valid.request->stdinBytesLimit == 1048576);
  REQUIRE(valid.request->argv.empty());
  REQUIRE(valid.request->projectDirectory && valid.request->entryFile &&
          valid.request->outputDirectory && valid.request->assetsDirectory);
  char content[12]{};
  REQUIRE(read(valid.request->entryFile.get(), content, 12) == 12);
  REQUIRE(std::string(content, 12) == "package main");
  REQUIRE((fcntl(valid.request->entryFile.get(), F_GETFD) & FD_CLOEXEC) != 0);

  for (const std::string& key : std::vector<std::string>{"action", "language", "projectRoot", "entry",
                                "outputDir", "assetsRoot", "timeoutMs", "stdinPresent", "argv"}) {
    auto missing = request;
    omit(missing, key);
    REQUIRE(!semantic(missing).request);
    auto wrong = request;
    set(wrong, key, "null");
    REQUIRE(!semantic(wrong).request);
  }
  auto fields = request;
  set(fields, "action", quote("compile"));
  REQUIRE(semantic(fields).code == ErrorCode::UnsupportedAction);
  fields = request; set(fields, "language", quote("python"));
  REQUIRE(semantic(fields).code == ErrorCode::UnsupportedLanguage);
  fields = request; set(fields, "stdinPresent", "\"false\"");
  REQUIRE(semantic(fields).code == ErrorCode::BadRequest);
  fields = request; set(fields, "stdinPresent", "true");
  auto supplied = semantic(fields);
  REQUIRE(supplied.request.has_value() && supplied.request->stdinPresent);
  fields = request; set(fields, "options", "{}");
  REQUIRE(semantic(fields).request.has_value());
  for (const std::string& options : std::vector<std::string>{"[]", "null", "false", "{\"env\":{}}", "{\"executable\":\"/bin/sh\"}"}) {
    fields = request; set(fields, "options", options);
    REQUIRE(!semantic(fields).request);
  }
  auto other_lease = lease();
  set(other_lease, "packageName", quote("com.azurekiln.qfli.python.toolchain"));
  fields = request; set(fields, "lease", object(other_lease));
  REQUIRE(semantic(fields).code == ErrorCode::PackageChanged);
}

void testCompiledAbiTrustBoundary() {
  for (const std::string& abi : std::vector<std::string>{"arm64-v8a", "x86_64", ""}) {
    auto value = lease(); set(value, "abi", quote(abi));
    auto fields = identity(); set(fields, "lease", object(value));
    REQUIRE(parseTrustedRequest(object(fields)).has_value() ==
            (!compiledAbi().empty() && abi == compiledAbi()));
  }
}

void testSemanticEscapedNulTrustBoundary() {
  Fixture fixture;
  for (const std::string& key : std::vector<std::string>{"entry", "argv"}) {
    auto fields = fixture.fields();
    set(fields, key, key == "entry" ? "\"src/main.go\\u0000.go\"" : "[\"before\\u0000after\"]");
    const auto trusted = parseTrustedRequest(object(fields));
    REQUIRE(trusted.has_value());
    REQUIRE(trusted->session().sessionId == "0123456789abcdef0123456789abcdef");
    // The caller emits accepted with this trusted session before phase 2.
    const auto result = validateGoRequest(*trusted, static_cast<std::uint32_t>(getuid()));
    REQUIRE(!result.request && result.code == ErrorCode::BadRequest);
    set(fields, key, key == "entry" ? std::string("\"src/main.go") + '\0' + ".go\""
                                    : std::string("[\"before") + '\0' + "after\"]");
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
}

void testPackageNameTrustBoundary() {
  const auto parse = [](const std::string& encoded) {
    auto value = lease(); set(value, "packageName", encoded);
    auto fields = identity(); set(fields, "lease", object(value));
    return parseTrustedRequest(object(fields));
  };
  const auto escaped = [](std::string_view text) {
    constexpr char hex[] = "0123456789abcdef";
    std::string result = "\"";
    for (unsigned char c : text) {
      result += "\\u00";
      result += hex[c >> 4]; result += hex[c & 15];
    }
    return result + '"';
  };
  for (const std::string& package : std::vector<std::string>{
      "a.b", "a.B", "A.B0_", "com.Example_tool.V2", "a.class",
      "com.azurekiln.qfli.cpp.toolchain", "com.azurekiln.qfli.dart.toolchain",
      "com.azurekiln.qfli.go.toolchain", "com.azurekiln.qfli.java.toolchain",
      "com.azurekiln.qfli.json.toolchain", "com.azurekiln.qfli.script.toolchain",
      "com.azurekiln.qfli.note.toolchain", "com.azurekiln.qfli.pyflow.toolchain",
      "com.azurekiln.qfli.rust.toolchain", "com.azurekiln.qfli.sql.toolchain",
      "com.azurekiln.qfli.web.toolchain", "com.example.unlisted",
      "com.azurekiln.qflistudio", "a." + std::string(199, 'a'),
      "a." + std::string(220, 'a'), "a." + std::string(221, 'a')}) {
    for (const auto& encoded : {quote(package), escaped(package)}) {
      const auto trusted = parse(encoded);
      REQUIRE(trusted.has_value());
      REQUIRE(trusted->session().lease.packageName == package);
    }
  }
  const auto equivalent = parse("\"\\u0061\\u002eb\"");
  REQUIRE(equivalent.has_value() && equivalent->session().lease.packageName == "a.b");

  for (const std::string& package : std::vector<std::string>{
      "", "a", "ab", "android", ".a", "a.", "a..b", ".", "..",
      "1a.b", "_a.b", "a.1b", "a._b", "a.$b", "a.b-c", "a.b+c",
      "a/b", "a\\b", "a:b", "a.\"b", "a.%62",
      "a." + std::string(222, 'a'), "a." + std::string(254, 'a')}) {
    REQUIRE(!parse(quote(package)));
    REQUIRE(!parse(escaped(package)));
  }
  for (const std::string& control : std::vector<std::string>{
      " ", "\t", "\r", "\n", "\r\n", std::string(1, '\0'), "\x7f"}) {
    for (const std::string& package : {control + "a.b", "a." + control + 'b', "a.b" + control}) {
      REQUIRE(!parse(quote(package)));
      REQUIRE(!parse(escaped(package)));
    }
  }
  for (const std::string& package : std::vector<std::string>{
      "\xc3\xa9.b", "a.\xe4\xb8\xad", "\xef\xbd\x81.b", "a\xef\xbc\x8e" "b",
      "a.b\xe2\x80\xa8", "a.b\xe2\x80\xa9", "a.\xf0\x9f\x98\x80"})
    REQUIRE(!parse(quote(package)));
  for (const std::string& encoded : std::vector<std::string>{
      "\"\\u00e9.b\"", "\"a.\\u4e2d\"", "\"\\uff41.b\"", "\"a\\uff0eb\"",
      "\"a.b\\u2028\"", "\"a.b\\u2029\"", "\"a.\\ud83d\\ude00\""})
    REQUIRE(!parse(encoded));

  for (const std::string& wrong_type : std::vector<std::string>{
      "null", "123", "true", "false", "[]", "{}"})
    REQUIRE(!parse(wrong_type));
  auto value = lease(); omit(value, "packageName");
  auto fields = identity(); set(fields, "lease", object(value));
  REQUIRE(!parseTrustedRequest(object(fields)));
  value = lease(); value.push_back(value.front());
  set(fields, "lease", object(value));
  REQUIRE(!parseTrustedRequest(object(fields)));
  auto duplicate = object(lease());
  duplicate.insert(duplicate.size() - 1, ",\"package\\u004eame\":\"a.b\"");
  set(fields, "lease", duplicate);
  REQUIRE(!parseTrustedRequest(object(fields)));
}

void testUntrustedEnvelopeAndLease() {
  const auto original = identity();
  for (const std::string& field : std::vector<std::string>{"protocol", "sessionId", "lease"}) {
    auto fields = original; omit(fields, field);
    REQUIRE(!parseTrustedRequest(object(fields)));
    fields = original; set(fields, field, "false");
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  auto fields = original;
  set(fields, "protocol", quote("qfli-toolchain/2"));
  REQUIRE(!parseTrustedRequest(object(fields)));
  for (const std::string& id : std::vector<std::string>{std::string(31, 'a'), std::string(33, 'a'), std::string(64, 'a'),
                               std::string(32, 'A'), std::string(32, 'g'), std::string(32, '\0')}) {
    fields = original; set(fields, "sessionId", quote(id));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& key : std::vector<std::string>{"packageName", "longVersionCode", "abi", "manifestSha256"}) {
    auto value = lease(); omit(value, key);
    fields = original; set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
    value = lease(); set(value, key, "123");
    set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& package : std::vector<std::string>{"", "go", "1com.test", "com..test", "com.test.",
                                    ".com.test", "com.test-name", "com.2name", "com.test/name"}) {
    auto value = lease(); set(value, "packageName", quote(package));
    fields = original; set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& version : std::vector<std::string>{"", "0", "00", "01", "-1", "+1", "1.0", "1e2", " 1", "1 ",
      "9223372036854775808", "9999999999999999999", "10000000000000000000"}) {
    auto value = lease(); set(value, "longVersionCode", quote(version));
    fields = original; set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& version : std::vector<std::string>{"1", "9007199254740993", "9223372036854775807"}) {
    auto value = lease(); set(value, "longVersionCode", quote(version));
    fields = original; set(fields, "lease", object(value));
    const auto trusted = parseTrustedRequest(object(fields));
    REQUIRE(trusted.has_value() && trusted->session().lease.longVersionCode == version);
  }
  for (const std::string& abi : std::vector<std::string>{"armeabi-v7a", "x86", "arm64", "X86_64"}) {
    auto value = lease(); set(value, "abi", quote(abi));
    fields = original; set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& hash : std::vector<std::string>{std::string(63, 'a'), std::string(65, 'a'), std::string(64, 'A'), std::string(64, 'z')}) {
    auto value = lease(); set(value, "manifestSha256", quote(hash));
    fields = original; set(fields, "lease", object(value));
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  auto value = lease(); set(value, "extra", "null");
  fields = original; set(fields, "lease", object(value));
  REQUIRE(!parseTrustedRequest(object(fields)));
  value = lease(); value.push_back(value.front());
  set(fields, "lease", object(value));
  REQUIRE(!parseTrustedRequest(object(fields)));
  fields = original; fields.push_back(fields.front());
  REQUIRE(!parseTrustedRequest(object(fields)));
  fields = original; set(fields, "unknown", "1");
  REQUIRE(!parseTrustedRequest(object(fields)));
  auto escaped_duplicate = object(original);
  escaped_duplicate.insert(escaped_duplicate.size() - 1, ",\"pro\\u0074ocol\":\"qfli-toolchain/1\"");
  REQUIRE(!parseTrustedRequest(escaped_duplicate));
}

void testStrictJsonUnicodeAndBounds() {
  const auto base = object(identity());
  for (const std::string& invalid : std::vector<std::string>{"", "null", "[]", "1", base + "{}", base + "x",
                                    base + std::string(1, '\0'), "\xef\xbb\xbf" + base,
                                    base.substr(0, base.size() - 1), "{\"x\":1,}", "{\"x\":01}"})
    REQUIRE(!parseTrustedRequest(invalid));
  for (const std::string& invalid : std::vector<std::string>{"\"\\ud800\"", "\"\\udc00\"", "\"\\ud800A\"",
                                    "\"\\ud800\\u0001\"", "\"\\uZZZZ\"", "\"\\x20\"",
                                    "01", "1.", "1e", "+1", "NaN", "[1,]", "{\"a\":1,\"a\":2}"}) {
    auto fields = identity(); set(fields, "options", invalid);
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  for (const std::string& invalid : std::vector<std::string>{"\xc0\xaf", "\xed\xa0\x80", "\xf4\x90\x80\x80", "\xff", "\xe2\x82"}) {
    auto fields = identity(); set(fields, "action", std::string("\"") + invalid + '"');
    REQUIRE(!parseTrustedRequest(object(fields)));
  }
  auto fields = identity();
  set(fields, "argv", "[\"\\u0000\",\"\\ud83d\\ude00\",\"\\b\\f\\n\\r\\t\\/\\\\\\\"\"]");
  REQUIRE(parseTrustedRequest(object(fields)).has_value());
  set(fields, "options", std::string(18, '[') + '0' + std::string(18, ']'));
  REQUIRE(!parseTrustedRequest(object(fields)));
  std::string nodes = "[";
  for (int i = 0; i < 8193; ++i) { if (i) nodes += ','; nodes += '0'; }
  nodes += ']';
  set(fields, "options", nodes);
  REQUIRE(!parseTrustedRequest(object(fields)));
  const std::string exact = base + std::string(kMaxRequestBytes - base.size(), ' ');
  REQUIRE(parseTrustedRequest(exact).has_value());
  REQUIRE(!parseTrustedRequest(exact + ' '));
}

void testArgumentsTimeoutAndEffectiveLimits() {
  Fixture fixture;
  auto fields = fixture.fields();
  const auto argument = quote(std::string(4096, 'x'));
  set(fields, "argv", "[" + argument + ',' + argument + ',' + argument + ',' + argument + ']');
  auto four = semantic(fields);
  REQUIRE(four.request.has_value() && four.request->argv.size() == 4);
  set(fields, "argv", "[" + argument + ',' + argument + ',' + argument + ',' + argument + ",\"x\"]");
  REQUIRE(semantic(fields).code == ErrorCode::PayloadTooLarge);
  set(fields, "argv", '[' + quote(std::string(4097, 'x')) + ']');
  REQUIRE(semantic(fields).code == ErrorCode::PayloadTooLarge);
  set(fields, "argv", "[\"\\u0000\"]");
  REQUIRE(semantic(fields).code == ErrorCode::BadRequest);
  set(fields, "argv", "[1]");
  REQUIRE(semantic(fields).code == ErrorCode::BadRequest);
  set(fields, "argv", "[\"\\ud83d\\ude00\"]");
  auto unicode = semantic(fields);
  REQUIRE(unicode.request.has_value() && unicode.request->argv[0] == "\xf0\x9f\x98\x80");
  std::string supplementary;
  for (int i = 0; i < 1024; ++i) supplementary += "\xf0\x9f\x98\x80";
  set(fields, "argv", '[' + quote(supplementary) + ']');
  REQUIRE(semantic(fields).request.has_value());
  set(fields, "argv", '[' + quote(supplementary + "\xf0\x9f\x98\x80") + ']');
  REQUIRE(semantic(fields).code == ErrorCode::PayloadTooLarge);
  std::string many = "[";
  for (int i = 0; i < 64; ++i) { if (i) many += ','; many += "\"\""; }
  many += ']'; set(fields, "argv", many);
  auto sixty_four = semantic(fields);
  REQUIRE(sixty_four.request.has_value() && sixty_four.request->argv.size() == 64);
  many.insert(many.size() - 1, ",\"\""); set(fields, "argv", many);
  REQUIRE(semantic(fields).code == ErrorCode::PayloadTooLarge);

  fields = fixture.fields();
  for (const std::string& timeout : std::vector<std::string>{"999", "120001", "-1", "1000.0", "1000.5", "1e3", "1E+3", "1e-3", "-0", "\"1000\"", "18446744073709551616"}) {
    set(fields, "timeoutMs", timeout);
    REQUIRE(!semantic(fields).request);
  }
  set(fields, "timeoutMs", "120000");
  auto maximum = semantic(fields);
  REQUIRE(maximum.request.has_value() && maximum.request->timeoutMs == 120000);
  REQUIRE(!semantic(fields, {64, 16384, 1048576, 119999}).request);
  auto capped = semantic(fields, {1000, 999999, 9999999, 999999});
  REQUIRE(capped.request.has_value() && capped.request->stdinBytesLimit == 1048576);
  auto zero_input = semantic(fields, {64, 16384, 0, 120000});
  REQUIRE(zero_input.request.has_value() && zero_input.request->stdinBytesLimit == 0);
  REQUIRE(semantic(fields, {64, 16384, 1, 999}).code == ErrorCode::ManifestInvalid);
  fields = fixture.fields(); set(fields, "argv", "[\"ab\"]");
  REQUIRE(!semantic(fields, {0, 16384, 1048576, 120000}).request);
  REQUIRE(!semantic(fields, {64, 1, 1048576, 120000}).request);
}

void testCanonicalPathsAndNoFollow() {
  Fixture fixture;
  auto fields = fixture.fields();
  for (const std::string& entry : std::vector<std::string>{"", "/src/main.go", "../main.go", "src/../main.go", "src/./main.go",
                                  "src//main.go", "src/main.go/", "src/main.GO", "src", "missing.go",
                                  std::string(241, 'a') + ".go", std::string("src/main.go\0x", 13)}) {
    set(fields, "entry", quote(entry));
    REQUIRE(!semantic(fields).request);
  }
  fields = fixture.fields();
  for (const std::string& noncanonical : std::vector<std::string>{
      "C:main.go", "z:main.go", "slash\\name.go", "control\nname.go",
      "control\x1f" "name.go", "delete\x7f" "name.go"}) {
    // These are real POSIX filenames. Refusal must follow protocol lexical
    // rules, not merely fail because a test pathname does not exist.
    file(fixture.project + '/' + noncanonical, "package main\n");
    set(fields, "entry", quote(noncanonical));
    REQUIRE(!semantic(fields).request);
  }
  directory(fixture.project + "/C:");
  file(fixture.project + "/C:/main.go", "package main\n");
  set(fields, "entry", quote("C:/main.go"));
  REQUIRE(!semantic(fields).request);
  directory(fixture.project + "/nested");
  file(fixture.project + "/nested/has:colon.go", "package main\n");
  set(fields, "entry", quote("nested/has:colon.go"));
  REQUIRE(!semantic(fields).request);
  fields = fixture.fields();
  const std::string maximum_entry = std::string(237, 'x') + ".go";
  file(fixture.project + '/' + maximum_entry, "package main\n");
  set(fields, "entry", quote(maximum_entry));
  REQUIRE(semantic(fields).request.has_value());
  const std::string unicode_entry = "src/\xe7\xa4\xba\xe4\xbe\x8b.go";
  file(fixture.project + '/' + unicode_entry, "package main\n");
  set(fields, "entry", quote(unicode_entry));
  REQUIRE(semantic(fields).request.has_value());
  // Ancestors need search permission, not read/enumeration permission.
  REQUIRE(chmod(fixture.root.c_str(), 0300) == 0);
  REQUIRE(chmod((fixture.project + "/src").c_str(), 0300) == 0);
  REQUIRE(semantic(fields).request.has_value());
  REQUIRE(chmod(fixture.root.c_str(), 0700) == 0);
  REQUIRE(chmod((fixture.project + "/src").c_str(), 0700) == 0);
  fields = fixture.fields();
  for (const std::string& key : std::vector<std::string>{"projectRoot", "outputDir", "assetsRoot"}) {
    for (const std::string& path : std::vector<std::string>{"", "relative", fixture.project + "/", fixture.project + "/../project",
                                   fixture.root + "//project", fixture.root + "/missing",
                                   std::string(4097, '/'), fixture.project + std::string(1, '\0')}) {
      auto bad = fields; set(bad, key, quote(path));
      REQUIRE(!semantic(bad).request);
    }
  }
  REQUIRE(symlink((fixture.project + "/src/main.go").c_str(), (fixture.project + "/link.go").c_str()) == 0);
  REQUIRE(symlink((fixture.project + "/src").c_str(), (fixture.project + "/linkdir").c_str()) == 0);
  REQUIRE(symlink(fixture.project.c_str(), (fixture.root + "/project-link").c_str()) == 0);
  REQUIRE(symlink(fixture.output.c_str(), (fixture.root + "/output-link").c_str()) == 0);
  REQUIRE(symlink(fixture.assets.c_str(), (fixture.root + "/assets-link").c_str()) == 0);
  set(fields, "entry", quote("link.go")); REQUIRE(!semantic(fields).request);
  set(fields, "entry", quote("linkdir/main.go")); REQUIRE(!semantic(fields).request);
  fields = fixture.fields(); set(fields, "projectRoot", quote(fixture.root + "/project-link"));
  REQUIRE(!semantic(fields).request);
  fields = fixture.fields(); set(fields, "outputDir", quote(fixture.root + "/output-link"));
  REQUIRE(!semantic(fields).request);
  fields = fixture.fields(); set(fields, "assetsRoot", quote(fixture.root + "/assets-link"));
  REQUIRE(!semantic(fields).request);
  directory(fixture.project + "/directory.go");
  REQUIRE(mkfifo((fixture.project + "/fifo.go").c_str(), 0600) == 0);
  fields = fixture.fields(); set(fields, "entry", quote("directory.go"));
  REQUIRE(!semantic(fields).request);
  set(fields, "entry", quote("fifo.go")); REQUIRE(!semantic(fields).request);
  fields = fixture.fields();
  REQUIRE(chmod(fixture.output.c_str(), 0755) == 0);
  REQUIRE(!semantic(fields).request);
  REQUIRE(chmod(fixture.output.c_str(), 0700) == 0);
  const auto trusted = parseTrustedRequest(object(fields)); REQUIRE(trusted.has_value());
  REQUIRE(!validateGoRequest(*trusted, static_cast<std::uint32_t>(getuid()) + 1).request);

  // Descriptors retain the validated regular inode after a pathname replacement.
  auto anchored = semantic(fields); REQUIRE(anchored.request.has_value());
  REQUIRE(rename((fixture.project + "/src/main.go").c_str(), (fixture.project + "/src/original.go").c_str()) == 0);
  REQUIRE(symlink("/dev/null", (fixture.project + "/src/main.go").c_str()) == 0);
  struct stat metadata {};
  REQUIRE(fstat(anchored.request->entryFile.get(), &metadata) == 0 && S_ISREG(metadata.st_mode));
  REQUIRE(!semantic(fields).request);
}

void testSafeRequestFileAndOwnership() {
  Fixture fixture;
  const auto bytes = object(fixture.fields());
  const auto path = fixture.session + "/request.json";
  const auto uid = static_cast<std::uint32_t>(getuid());
  file(path, bytes);
  const auto read = readRequestFile(path, uid);
  REQUIRE(read.has_value());
  REQUIRE(read->bytes == bytes && read->sessionDirectory);
  REQUIRE(parseTrustedRequest(read->bytes).has_value());
  const auto read_again = readRequestFile(path, uid);
  REQUIRE(read_again.has_value() && read_again->bytes == bytes);
  REQUIRE(!readRequestFile(path, uid + 1));
  REQUIRE(!readRequestFile("relative.json", uid));
  REQUIRE(!readRequestFile(fixture.session + "/../session/request.json", uid));
  REQUIRE(!readRequestFile(path + '/', uid));
  REQUIRE(!readRequestFile(path + std::string(1, '\0'), uid));
  REQUIRE(!readRequestFile(fixture.session + "/missing.json", uid));
  REQUIRE(chmod(path.c_str(), 0644) == 0);
  REQUIRE(!readRequestFile(path, uid));
  REQUIRE(chmod(path.c_str(), 0600) == 0);
  REQUIRE(chmod(fixture.session.c_str(), 0755) == 0);
  REQUIRE(!readRequestFile(path, uid));
  REQUIRE(chmod(fixture.session.c_str(), 0700) == 0);
  REQUIRE(symlink(path.c_str(), (fixture.session + "/link.json").c_str()) == 0);
  REQUIRE(!readRequestFile(fixture.session + "/link.json", uid));
  REQUIRE(symlink(fixture.session.c_str(), (fixture.root + "/session-link").c_str()) == 0);
  REQUIRE(!readRequestFile(fixture.root + "/session-link/request.json", uid));
  REQUIRE(mkfifo((fixture.session + "/fifo.json").c_str(), 0600) == 0);
  REQUIRE(!readRequestFile(fixture.session + "/fifo.json", uid));
  directory(fixture.session + "/directory.json", 0600);
  REQUIRE(!readRequestFile(fixture.session + "/directory.json", uid));
  file(fixture.session + "/empty.json", "");
  const auto empty = readRequestFile(fixture.session + "/empty.json", uid);
  REQUIRE(empty.has_value() && !parseTrustedRequest(empty->bytes));
  file(fixture.session + "/exact.json", bytes + std::string(kMaxRequestBytes - bytes.size(), ' '));
  const auto exact = readRequestFile(fixture.session + "/exact.json", uid);
  REQUIRE(exact.has_value() && exact->bytes.size() == kMaxRequestBytes);
  file(fixture.session + "/large.json", std::string(kMaxRequestBytes + 1, ' '));
  REQUIRE(!readRequestFile(fixture.session + "/large.json", uid));
  REQUIRE(kUntrustedRequestDiagnostic == "Invalid toolchain request.\n");
  REQUIRE(kUntrustedRequestDiagnostic.size() <= 4096);
  REQUIRE(kUntrustedRequestExitCode == 2);
}

}  // namespace

int main() {
  std::vector<std::pair<const char*, void (*)()>> tests = {
      {"compiled ABI pre-accept identity", testCompiledAbiTrustBoundary},
      {"semantic escaped NUL phase boundary", testSemanticEscapedNulTrustBoundary},
      {"decoded package name syntax and trust boundary", testPackageNameTrustBoundary},
      {"two-phase correlation and semantic errors", testTwoPhaseTrustAndSemanticErrors},
      {"untrusted envelope and lease", testUntrustedEnvelopeAndLease},
      {"strict JSON, UTF-8 and bounds", testStrictJsonUnicodeAndBounds},
      {"arguments, timeout and effective limits", testArgumentsTimeoutAndEffectiveLimits},
      {"canonical confined paths and no-follow", testCanonicalPathsAndNoFollow},
      {"safe request read and ownership", testSafeRequestFileAndOwnership},
  };
  if (compiledAbi().empty()) {
    std::cout << "SKIP 8 supported-ABI suites: compiled architecture is unsupported\n";
    tests.resize(1);
  }
  std::size_t failed = 0;
  for (const auto& test : tests) {
    try { test.second(); std::cout << "PASS " << test.first << '\n'; }
    catch (const std::exception& error) {
      ++failed; std::cerr << "FAIL " << test.first << ": " << error.what() << '\n';
    }
  }
  std::cout << tests.size() - failed << " passed, " << failed << " failed\n";
  return failed == 0 ? 0 : 1;
}
