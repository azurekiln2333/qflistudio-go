// GitHub-hosted driver integration fixture. Never packaged as the Go runtime.
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <string>
#include <string_view>
#include <unistd.h>

namespace {
void output(int fd, std::string_view bytes) {
  while (!bytes.empty()) {
    const ssize_t count = write(fd, bytes.data(), bytes.size());
    if (count < 0 && errno == EINTR) continue;
    if (count <= 0) _exit(99);
    bytes.remove_prefix(static_cast<std::size_t>(count));
  }
}
char* receipt(const char* value) {
  const auto size = std::strlen(value) + 1;
  auto* result = static_cast<char*>(std::malloc(size));
  if (result != nullptr) std::memcpy(result, value, size);
  return result;
}
}  // namespace

extern "C" char* QfliGoToolchainRun(char* config) {
  const char* selected = std::getenv("QFLI_DRIVER_FIXTURE");
  const std::string mode = selected == nullptr ? "echo" : selected;
  if (mode == "exit") { output(1, "before-real-exit"); _exit(7); }
  if (mode == "signal") { kill(getpid(), SIGKILL); _exit(93); }
  if (mode == "error") {
    output(2, "fixture evaluation failed");
    return receipt("{\"exitCode\":1,\"kind\":\"evaluation_error\"}");
  }
  if (mode == "invalid-receipt") return receipt("{\"exitCode\":0,\"kind\":\"other\"}");
  if (mode == "hang") { for (;;) pause(); }
  if (mode == "timeout-incomplete-utf8") {
    output(1, "\xe2");
    output(2, "\xf0\x9f");
    for (;;) pause();
  }
  if (mode == "cancel-with-output") {
    // Keep both pipes readable after the parent receives cancellation. The
    // supervisor must terminate us, drain them, then emit its correlated error.
    signal(SIGTERM, SIG_IGN);
    output(1, "stdout-before-cancel");
    output(2, "stderr-before-cancel");
    kill(getppid(), SIGTERM);
    output(1, "stdout-after-cancel");
    output(2, "stderr-after-cancel");
    for (;;) pause();
  }
  if (mode == "flood") {
    const std::string bytes(4096, 'x');
    for (;;) output(1, bytes);
  }
  if (mode == "config") {
    char cwd[4096];
    if (getcwd(cwd, sizeof(cwd)) == nullptr)
      return receipt("{\"exitCode\":1,\"kind\":\"evaluation_error\"}");
    output(2, cwd);
    output(1, config);
    return receipt("{\"exitCode\":0,\"kind\":\"completed\"}");
  }
  char bytes[4096];
  for (;;) {
    const ssize_t count = read(0, bytes, sizeof(bytes));
    if (count < 0 && errno == EINTR) continue;
    if (count < 0) return receipt("{\"exitCode\":1,\"kind\":\"evaluation_error\"}");
    if (count == 0) break;
    output(1, std::string_view(bytes, static_cast<std::size_t>(count)));
  }
  output(2, "fixture-stderr");
  return receipt("{\"exitCode\":0,\"kind\":\"completed\"}");
}

extern "C" void QfliGoFree(char* result) { std::free(result); }
