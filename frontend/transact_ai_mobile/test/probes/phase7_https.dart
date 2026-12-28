import 'dart:convert';
import 'dart:io';

import 'package:transact_ai_mobile/services/api_service.dart';
import 'package:transact_ai_mobile/services/local_https.dart';
import 'phase2_http.dart' show MemoryStore, check;

Future<void> main(List<String> args) async {
  if (args.length != 3 ||
      !const {'--tls-only', '--disposable'}.contains(args[2])) {
    throw ArgumentError('Supply the origin, CA path and explicit probe mode');
  }
  final origin = Uri.parse(args.first);
  if (origin.scheme != 'https' ||
      origin.host != 'localhost' ||
      (args[2] == '--disposable' && origin.port == 18443)) {
    throw ArgumentError('Synthetic transactions require a disposable origin');
  }
  final pem = (await File(args[1]).readAsString()).trim();
  final ca = base64Encode(ascii.encode(pem));
  final untrusted = HttpClient(
    context: SecurityContext(withTrustedRoots: false),
  )..findProxy = (_) => 'DIRECT';
  try {
    await (await untrusted.getUrl(origin.resolve('/ready'))).close();
    throw StateError('Accepted a certificate without the private CA');
  } on HandshakeException {
    // The same endpoint must fail without the explicitly supplied local root.
  } finally {
    untrusted.close(force: true);
  }
  for (final invalid in ['http://localhost', 'https://not-local.invalid']) {
    try {
      localHttpsClient(Uri.parse(invalid), ca).close();
      throw StateError('Unexpected local CA acceptance');
    } on ArgumentError {
      // Only loopback HTTPS may use this certificate.
    }
  }
  final transport = localHttpsClient(origin, ca);
  try {
    final ready = await transport.get(origin.resolve('/ready'));
    check(ready.statusCode == 200, 'Local TLS readiness');
    if (args[2] == '--tls-only') {
      stdout.writeln(
        'PASS local TLS, untrusted CA rejection and origin restriction',
      );
      return;
    }
    final store = MemoryStore();
    final api = ApiService(store, origin, client: transport);
    await api.signup(
      'Mobile',
      'mobile@example.test',
      '12025550107',
      'SecureFixture987!',
    );
    check(
      (await api.getSummary())['total_transactions'] == 0,
      'New account isolation',
    );
    const sms = 'Paid Rs 75.25 at Uber Trip. UTR 701010000007';
    for (final replay in [false, true]) {
      final row = await api.classify(sms, eventId: 'mobile-7');
      check(
        row['amount'] == 75.25 &&
            row['category'] == 'transport' &&
            row['duplicate'] == replay,
        'Ride and replay',
      );
    }
    final restored = ApiService(store, origin, client: transport);
    check(await restored.restore(), 'Session restoration');
    final summary = await restored.getSummary();
    check(
      summary['total_spent'] == 75.25 && summary['total_transactions'] == 1,
      'Wrong account total',
    );
    await restored.logout();
    check(store.value == null, 'Logout');
    stdout.writeln(
      'PASS Dart TLS client, untrusted CA rejection, origin restriction, signup, restore, Uber, replay, totals and logout',
    );
  } finally {
    transport.close();
  }
}
