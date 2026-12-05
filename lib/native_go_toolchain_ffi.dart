import 'dart:convert';
import 'dart:ffi';
import 'dart:isolate';

import 'package:ffi/ffi.dart';

import 'native_go_analysis_ffi.dart' show openGoRuntimeLibrary;

const int nativeGoOperationMaximumToken = 9007199254740991;
const int nativeGoOperationRequestByteLimit = 262144;
const int nativeGoOperationMaximumRemainingMs = 120000;

enum NativeGoOperationStopReason {
  cancel('cancel'),
  dispose('dispose'),
  timeout('timeout'),
  close('close'),
  receiverError('receiver_error'),
  completed('completed');

  const NativeGoOperationStopReason(this.wire);

  final String wire;
}

class NativeGoOperationRequest {
  const NativeGoOperationRequest({
    required this.projectRoot,
    required this.entryPath,
    this.argv = const <String>[],
    this.stdinPresent = false,
    this.stdin = '',
  });

  final String projectRoot;
  final String entryPath;
  final List<String> argv;
  final bool stdinPresent;
  final String stdin;

  String encode() {
    final arguments = List<String>.of(argv);
    _validateText(projectRoot, 'projectRoot');
    _validateText(entryPath, 'entryPath');
    _validateText(stdin, 'stdin');
    for (final argument in arguments) {
      _validateText(argument, 'argv');
    }
    final encoded = jsonEncode(<String, Object>{
      'projectRoot': projectRoot,
      'entryPath': entryPath,
      'argv': arguments,
      'stdinPresent': stdinPresent,
      'stdin': stdin,
    });
    if (utf8.encode(encoded).length > nativeGoOperationRequestByteLimit) {
      throw ArgumentError('Encoded Go operation request exceeds 256 KiB');
    }
    return encoded;
  }
}

class NativeGoOperationOutcome {
  const NativeGoOperationOutcome({
    required this.exitCode,
    required this.reason,
    required this.stdout,
    required this.stderr,
    required this.outputTruncated,
  });

  final int exitCode;
  final String reason;
  final String stdout;
  final String stderr;
  final bool outputTruncated;
}

class NativeGoOperationState {
  const NativeGoOperationState({
    required this.token,
    required this.phase,
    required this.started,
    required this.executionReturned,
    required this.resourcesReleased,
    required this.outcome,
    required this.cleanupError,
  });

  final int token;
  final String phase;
  final bool started;
  final bool executionReturned;
  final bool resourcesReleased;
  final NativeGoOperationOutcome? outcome;
  final String cleanupError;
}

class NativeGoOperationException implements Exception {
  const NativeGoOperationException(this.operation, this.message);

  final String operation;
  final String message;

  @override
  String toString() => 'NativeGoOperationException($operation): $message';
}

/// Private client for trusted in-app callers. It does not activate a receiver.
class NativeGoToolchainOperationClient {
  const NativeGoToolchainOperationClient({required this.temporaryParent});

  final String temporaryParent;

  int reserve() {
    _validateText(temporaryParent, 'temporaryParent');
    if (temporaryParent.isEmpty) {
      throw ArgumentError.value(temporaryParent, 'temporaryParent', 'is required');
    }
    final encoded = _invokeOperation('reserve', 0, 0, temporaryParent);
    return _parseState(encoded, 'reserve').token;
  }

  /// Call after reserve returns. Sample the owner's original deadline before
  /// snapshotting input, so encoding and isolate startup consume the same budget.
  Future<NativeGoOperationState> commit({
    required int token,
    required int Function() remainingMs,
    required NativeGoOperationRequest request,
  }) {
    _validateToken(token);
    final budget = remainingMs();
    if (budget < 0 || budget > nativeGoOperationMaximumRemainingMs) {
      throw ArgumentError.value(budget, 'remainingMs', 'must be within 0..120000');
    }
    final encoded = request.encode();
    return _offloadOperation('commit', token, budget, encoded);
  }

  Future<NativeGoOperationState> status(int token) {
    _validateToken(token);
    return _offloadOperation('status', token, 0, '');
  }

  Future<NativeGoOperationState> stop({
    required int token,
    required NativeGoOperationStopReason reason,
  }) {
    _validateToken(token);
    return _offloadOperation('stop', token, 0, reason.wire);
  }
}

// This top-level closure captures only primitive values. Native pointers,
// libraries and FFI functions are created and released inside the worker.
Future<NativeGoOperationState> _offloadOperation(
  String operation,
  int token,
  int remainingMs,
  String input,
) async {
  final encoded = await Isolate.run(
    () => _invokeOperation(operation, token, remainingMs, input),
  );
  return _parseState(encoded, operation, expectedToken: token);
}

typedef _ReserveNative = Pointer<Utf8> Function(Pointer<Utf8>);
typedef _ReserveDart = Pointer<Utf8> Function(Pointer<Utf8>);
typedef _CommitNative = Pointer<Utf8> Function(Uint64, Int64, Pointer<Utf8>);
typedef _CommitDart = Pointer<Utf8> Function(int, int, Pointer<Utf8>);
typedef _TokenNative = Pointer<Utf8> Function(Uint64);
typedef _TokenDart = Pointer<Utf8> Function(int);
typedef _StopNative = Pointer<Utf8> Function(Uint64, Pointer<Utf8>);
typedef _StopDart = Pointer<Utf8> Function(int, Pointer<Utf8>);
typedef _FreeNative = Void Function(Pointer<Utf8>);
typedef _FreeDart = void Function(Pointer<Utf8>);

String _invokeOperation(
  String operation,
  int token,
  int remainingMs,
  String input,
) {
  final library = openGoRuntimeLibrary();
  final free = library.lookupFunction<_FreeNative, _FreeDart>('QfliGoFree');
  final text = input.toNativeUtf8();
  try {
    final response = switch (operation) {
      'reserve' => library.lookupFunction<_ReserveNative, _ReserveDart>(
        'QfliGoOperationReserve',
      )(text),
      'commit' => library.lookupFunction<_CommitNative, _CommitDart>(
        'QfliGoOperationCommit',
      )(token, remainingMs, text),
      'status' => library.lookupFunction<_TokenNative, _TokenDart>(
        'QfliGoOperationStatus',
      )(token),
      'stop' => library.lookupFunction<_StopNative, _StopDart>(
        'QfliGoOperationStop',
      )(token, text),
      _ => throw ArgumentError.value(operation, 'operation'),
    };
    if (response == nullptr) {
      throw NativeGoOperationException(operation, 'returned no result');
    }
    try {
      return response.toDartString();
    } finally {
      free(response);
    }
  } finally {
    malloc.free(text);
  }
}

NativeGoOperationState _parseState(
  String encoded,
  String operation, {
  int? expectedToken,
}) {
  final json = _asObject(jsonDecode(encoded));
  if (json['ok'] == false && json['error'] is String) {
    throw NativeGoOperationException(operation, json['error'] as String);
  }
  final token = json['token'];
  final phase = json['phase'];
  final started = json['started'];
  final returned = json['executionReturned'];
  final released = json['resourcesReleased'];
  final cleanupError = json['cleanupError'];
  if (json['ok'] != true ||
      token is! int ||
      token < 1 ||
      token > nativeGoOperationMaximumToken ||
      (expectedToken != null && token != expectedToken) ||
      phase is! String ||
      !const {'reserved', 'running', 'returned', 'released'}.contains(phase) ||
      started is! bool ||
      returned is! bool ||
      released is! bool ||
      cleanupError is! String ||
      !json.containsKey('outcome')) {
    throw FormatException('Malformed Go operation $operation result');
  }
  final outcome = json['outcome'];
  return NativeGoOperationState(
    token: token,
    phase: phase,
    started: started,
    executionReturned: returned,
    resourcesReleased: released,
    outcome: outcome == null ? null : _decodeOutcome(_asObject(outcome)),
    cleanupError: cleanupError,
  );
}

NativeGoOperationOutcome _decodeOutcome(Map<String, Object?> json) {
  final exitCode = json['exitCode'];
  final reason = json['reason'];
  final stdout = json['stdout'];
  final stderr = json['stderr'];
  final truncated = json['outputTruncated'];
  if (exitCode is! int ||
      reason is! String ||
      stdout is! String ||
      stderr is! String ||
      truncated is! bool) {
    throw const FormatException('Malformed Go operation outcome');
  }
  return NativeGoOperationOutcome(
    exitCode: exitCode,
    reason: reason,
    stdout: stdout,
    stderr: stderr,
    outputTruncated: truncated,
  );
}

Map<String, Object?> _asObject(Object? value) {
  if (value is Map<String, Object?>) return value;
  throw const FormatException('Malformed Go operation JSON object');
}

void _validateToken(int token) {
  if (token < 1 || token > nativeGoOperationMaximumToken) {
    throw ArgumentError.value(token, 'token', 'must be within 1..2^53-1');
  }
}

void _validateText(String value, String name) {
  if (value.codeUnits.contains(0)) {
    throw ArgumentError.value(value, name, 'must not contain NUL');
  }
  for (var index = 0; index < value.length; index++) {
    final unit = value.codeUnitAt(index);
    if (unit < 0xD800 || unit > 0xDFFF) continue;
    if (unit > 0xDBFF ||
        index + 1 == value.length ||
        value.codeUnitAt(index + 1) < 0xDC00 ||
        value.codeUnitAt(index + 1) > 0xDFFF) {
      throw ArgumentError.value(value, name, 'contains an unpaired surrogate');
    }
    index++;
  }
}
