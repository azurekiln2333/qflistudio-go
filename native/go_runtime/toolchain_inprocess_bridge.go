//go:build cgo

package main

/*
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
*/
import "C"

import "fmt"

var toolchainOperations = newToolchainOperationPort(toolchainInProcessDeps{})

// These private entrypoints serve trusted in-app callers. Every response is an
// allocated UTF-8 JSON string; the caller releases it through QfliGoFree.
func toolchainOperationCString(value *C.char, limit int) ([]byte, error) {
	if value == nil {
		return nil, fmt.Errorf("operation string is required")
	}
	length := C.strnlen(value, C.size_t(limit+1))
	if length > C.size_t(limit) {
		return nil, fmt.Errorf("operation string exceeds its private limit")
	}
	return []byte(C.GoStringN(value, C.int(length))), nil
}

//export QfliGoOperationReserve
func QfliGoOperationReserve(trustedTempParent *C.char) *C.char {
	parent, err := toolchainOperationCString(trustedTempParent, toolchainOperationJSONLimit)
	if err != nil {
		return C.CString(toolchainOperationJSON(toolchainOperationSnapshot{}, err))
	}
	snapshot, err := toolchainOperations.reserve(string(parent))
	return C.CString(toolchainOperationJSON(snapshot, err))
}

//export QfliGoOperationCommit
func QfliGoOperationCommit(token C.uint64_t, remainingMs C.int64_t, requestJSON *C.char) *C.char {
	encoded, err := toolchainOperationCString(requestJSON, toolchainOperationJSONLimit)
	if err != nil {
		return C.CString(toolchainOperationJSON(toolchainOperationSnapshot{}, err))
	}
	snapshot, err := toolchainOperations.commit(uint64(token), int64(remainingMs), encoded)
	return C.CString(toolchainOperationJSON(snapshot, err))
}

//export QfliGoOperationStatus
func QfliGoOperationStatus(token C.uint64_t) *C.char {
	snapshot, err := toolchainOperations.status(uint64(token))
	return C.CString(toolchainOperationJSON(snapshot, err))
}

//export QfliGoOperationStop
func QfliGoOperationStop(token C.uint64_t, reason *C.char) *C.char {
	value, err := toolchainOperationCString(reason, len("receiver_error"))
	if err != nil {
		return C.CString(toolchainOperationJSON(toolchainOperationSnapshot{}, err))
	}
	snapshot, err := toolchainOperations.stop(uint64(token), string(value))
	return C.CString(toolchainOperationJSON(snapshot, err))
}
