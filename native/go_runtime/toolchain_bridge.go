//go:build cgo

package main

/*
#include <stdlib.h>
#include <string.h>
*/
import "C"

// QfliGoToolchainRun is private to the isolated toolchain worker. The caller
// forks before dlopen, redirects raw descriptors 0/1/2, and frees this allocated
// result with QfliGoFree. A genuine program os.Exit terminates the worker and
// does not return a receipt. The parent's wait status remains authoritative.
//
//export QfliGoToolchainRun
func QfliGoToolchainRun(configJSON *C.char) *C.char {
	if configJSON == nil {
		return C.CString(`{"exitCode":2,"kind":"invalid_config"}`)
	}
	length := C.strnlen(configJSON, 65537)
	if length > 65536 {
		return C.CString(`{"exitCode":2,"kind":"invalid_config"}`)
	}
	return C.CString(toolchainWorkerJSON([]byte(C.GoStringN(configJSON, C.int(length)))))
}
