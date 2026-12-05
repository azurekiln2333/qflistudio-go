import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:path/path.dart' as p;
import 'package:qfli_go/native_go_toolchain_ffi.dart';

void main() {
  test('rejects NUL and unpaired Dart surrogates', () {
    for (final invalid in <String>[
      String.fromCharCodes([0]),
      String.fromCharCodes([0xD800]),
      String.fromCharCodes([0xDC00]),
      String.fromCharCodes([0xD83D, 0xDE00, 0xD800]),
    ]) {
      for (final request in <NativeGoOperationRequest>[
        NativeGoOperationRequest(
          projectRoot: invalid,
          entryPath: '/project/main.go',
        ),
        NativeGoOperationRequest(projectRoot: '/project', entryPath: invalid),
        NativeGoOperationRequest(
          projectRoot: '/project',
          entryPath: '/project/main.go',
          argv: [invalid],
        ),
        NativeGoOperationRequest(
          projectRoot: '/project',
          entryPath: '/project/main.go',
          stdinPresent: true,
          stdin: invalid,
        ),
      ]) {
        expect(request.encode, throwsArgumentError);
      }
      expect(
        NativeGoToolchainOperationClient(temporaryParent: invalid).reserve,
        throwsArgumentError,
      );
    }
  });

  test('encodes supplementary Unicode without replacement', () {
    final encoded = const NativeGoOperationRequest(
      projectRoot: '/项目/目录',
      entryPath: '/项目/目录/主程序.go',
      argv: ['参数🙂', 'quote"\\'],
      stdinPresent: true,
      stdin: '输入\n💥',
    ).encode();
    final decoded = jsonDecode(utf8.decode(utf8.encode(encoded)));
    expect(decoded, {
      'projectRoot': '/项目/目录',
      'entryPath': '/项目/目录/主程序.go',
      'argv': ['参数🙂', 'quote"\\'],
      'stdinPresent': true,
      'stdin': '输入\n💥',
    });
  });

  final runtime = Platform.environment['QFLI_GO_RUNTIME_LIBRARY'];
  group('real native operation', () {
    late Directory sandbox;
    late Directory temporaryParent;
    late Directory project;
    late File entry;
    late NativeGoToolchainOperationClient client;
    int? activeToken;

    setUpAll(() {
      expect(runtime, isNotEmpty, reason: 'Configured native library is required');
      sandbox = Directory.systemTemp.createTempSync('native-operation-');
      temporaryParent = Directory(p.join(sandbox.path, 'temp'))..createSync();
      client = NativeGoToolchainOperationClient(
        temporaryParent: temporaryParent.path,
      );
    });

    setUp(() {
      expect(activeToken, isNull);
      project = sandbox.createTempSync('project-');
      entry = File(p.join(project.path, 'main.go'));
    });

    tearDown(() async {
      final token = activeToken;
      if (token != null) {
        await _release(client, token);
        activeToken = null;
      }
      project.deleteSync(recursive: true);
    });

    tearDownAll(() {
      expect(activeToken, isNull);
      expect(temporaryParent.listSync(), isEmpty);
      sandbox.deleteSync(recursive: true);
    });

    int reserve() {
      final token = client.reserve();
      activeToken = token;
      return token;
    }

    test('preserves detached input and real I/O through release', () async {
      const source = r'''
package main
import ("fmt"; "io"; "os")
func main() {
  data, err := io.ReadAll(os.Stdin)
  if err != nil { panic(err) }
  fmt.Println(os.Args[1])
  fmt.Printf("stdin=%s", string(data))
  fmt.Fprint(os.Stderr, "warning")
}
''';
      entry.writeAsStringSync(source);
      final deadline = Stopwatch()..start();
      final token = reserve();
      final arguments = ['参数🙂'];
      var sampled = false;
      final committing = client.commit(
        token: token,
        remainingMs: () {
          sampled = true;
          return _remaining(deadline);
        },
        request: NativeGoOperationRequest(
          projectRoot: project.path,
          entryPath: entry.path,
          argv: arguments,
          stdinPresent: true,
          stdin: '输入\n💥',
        ),
      );
      expect(sampled, isTrue);
      arguments[0] = 'changed after commit';
      expect((await committing).started, isTrue);
      final returned = await _returned(client, token);
      expect(returned.phase, 'returned');
      expect(returned.resourcesReleased, isFalse);
      expect(temporaryParent.listSync(), hasLength(1));
      expect(returned.outcome!.exitCode, 0);
      expect(returned.outcome!.reason, 'completed');
      expect(returned.outcome!.stdout, '参数🙂\nstdin=输入\n💥');
      expect(returned.outcome!.stderr, 'warning');
      expect(returned.outcome!.outputTruncated, isFalse);

      final released = await _release(
        client,
        token,
        reason: NativeGoOperationStopReason.completed,
      );
      expect(released.phase, 'released');
      expect(released.executionReturned, isTrue);
      expect(released.outcome!.stdout, returned.outcome!.stdout);
      expect(released.outcome!.stderr, returned.outcome!.stderr);
      final retained = await client.status(token);
      expect(retained.token, token);
      expect(retained.resourcesReleased, isTrue);
      expect(retained.outcome!.exitCode, 0);
      expect(retained.outcome!.stdout, returned.outcome!.stdout);
      expect(temporaryParent.listSync(), isEmpty);
      expect(entry.readAsStringSync(), source);
    });

    test('retains typed program exit through cleanup', () async {
      entry.writeAsStringSync(r'''
package main
import ("fmt"; "os")
func main() { fmt.Print("before exit"); os.Exit(7) }
''');
      final deadline = Stopwatch()..start();
      final token = reserve();
      await client.commit(
        token: token,
        remainingMs: () => _remaining(deadline),
        request: NativeGoOperationRequest(
          projectRoot: project.path,
          entryPath: entry.path,
        ),
      );
      final returned = await _returned(client, token);
      expect(returned.resourcesReleased, isFalse);
      expect(returned.outcome!.exitCode, 7);
      expect(returned.outcome!.reason, 'program_exit');
      final released = await _release(
        client,
        token,
        reason: NativeGoOperationStopReason.completed,
      );
      expect(released.outcome!.exitCode, 7);
      expect(released.outcome!.reason, 'program_exit');
      expect(released.outcome!.stdout, 'before exit');
    });

    test('early stop observes real execution and confirms release', () async {
      entry.writeAsStringSync(r'''
package main
import ("fmt"; "os"; "time")
func main() {
  fmt.Print("entered")
  if err := os.WriteFile("entered", []byte("ready"), 0600); err != nil { panic(err) }
  for { time.Sleep(20 * time.Millisecond) }
}
''');
      final deadline = Stopwatch()..start();
      final token = reserve();
      await client.commit(
        token: token,
        remainingMs: () => _remaining(deadline),
        request: NativeGoOperationRequest(
          projectRoot: project.path,
          entryPath: entry.path,
        ),
      );
      final marker = File(p.join(project.path, 'entered'));
      final wait = Stopwatch()..start();
      while (!marker.existsSync() && wait.elapsed < const Duration(seconds: 30)) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(marker.existsSync(), isTrue, reason: 'Go main did not enter');
      final released = await _release(client, token);
      expect(released.started, isTrue);
      expect(released.executionReturned, isTrue);
      expect(released.outcome!.exitCode, 130);
      expect(released.outcome!.reason, 'cancelled');
      expect(released.outcome!.stdout, 'entered');
      expect(entry.existsSync(), isTrue);
      expect(marker.readAsStringSync(), 'ready');
    });

    test('stale tokens preserve the reserved slot', () async {
      entry.writeAsStringSync('package main\nfunc main() {}\n');
      final stale = reserve();
      final stopped = await _release(client, stale);
      expect(stopped.started, isFalse);
      expect(stopped.executionReturned, isFalse);
      expect(stopped.outcome, isNull);
      final current = reserve();
      expect(current, greaterThan(stale));
      final staleStop = await client.stop(
        token: stale,
        reason: NativeGoOperationStopReason.dispose,
      );
      expect(staleStop.token, stale);
      expect(staleStop.resourcesReleased, isTrue);
      await expectLater(
        client.commit(
          token: stale,
          remainingMs: () => 120000,
          request: NativeGoOperationRequest(
            projectRoot: project.path,
            entryPath: entry.path,
          ),
        ),
        throwsA(isA<NativeGoOperationException>()),
      );
      final live = await client.status(current);
      expect(live.token, current);
      expect(live.phase, 'reserved');
      expect(live.started, isFalse);
      expect(live.resourcesReleased, isFalse);
      await _release(client, current);
      await expectLater(
        client.status(stale),
        throwsA(isA<NativeGoOperationException>()),
      );
      expect(temporaryParent.listSync(), isEmpty);
    });

    test('expired commits retain never-started proof', () async {
      entry.writeAsStringSync('package main\nfunc main() {}\n');
      for (final budget in [0, 1]) {
        final token = reserve();
        await Future<void>.delayed(const Duration(milliseconds: 20));
        await expectLater(
          client.commit(
            token: token,
            remainingMs: () => budget,
            request: NativeGoOperationRequest(
              projectRoot: project.path,
              entryPath: entry.path,
            ),
          ),
          throwsA(
            isA<NativeGoOperationException>().having(
              (error) => error.message,
              'native error',
              'timeout',
            ),
          ),
        );
        final neverStarted = await client.status(token);
        expect(neverStarted.token, token);
        expect(neverStarted.phase, 'released');
        expect(neverStarted.started, isFalse);
        expect(neverStarted.executionReturned, isFalse);
        expect(neverStarted.resourcesReleased, isTrue);
        expect(neverStarted.outcome, isNull);
        expect(neverStarted.cleanupError, isEmpty);
        expect(temporaryParent.listSync(), isEmpty);
      }
    });
  }, skip: runtime == null ? 'Requires rebuilt QFLI_GO_RUNTIME_LIBRARY' : false);
}

int _remaining(Stopwatch deadline) {
  final remaining = 120000 - deadline.elapsedMilliseconds;
  return remaining > 0 ? remaining : 0;
}

Future<NativeGoOperationState> _returned(
  NativeGoToolchainOperationClient client,
  int token,
) async {
  final wait = Stopwatch()..start();
  while (wait.elapsed < const Duration(seconds: 30)) {
    final state = await client.status(token);
    if (state.executionReturned) return state;
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
  throw StateError('Go operation $token did not return');
}

Future<NativeGoOperationState> _release(
  NativeGoToolchainOperationClient client,
  int token, {
  NativeGoOperationStopReason reason = NativeGoOperationStopReason.cancel,
}) async {
  final wait = Stopwatch()..start();
  while (wait.elapsed < const Duration(seconds: 10)) {
    final state = await client.stop(token: token, reason: reason);
    expect(state.cleanupError, isEmpty);
    if (state.resourcesReleased) {
      expect(!state.started || state.executionReturned, isTrue);
      return state;
    }
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
  throw StateError('Go operation $token did not release its resources');
}
