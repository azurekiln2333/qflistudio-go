//go:build !linux && !android

package main

// The Android worker ABI requires descriptor-relative no-follow source IO.
// Standalone and in-process OHOS execution use their existing entry points.
func runToolchainWorker(toolchainWorkerConfig) toolchainWorkerResult {
	return toolchainWorkerResult{ExitCode: 2, Kind: "invalid_config"}
}
