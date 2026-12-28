// Run only through backend/tests/test_phase12_mobile.py with an isolated API.
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:transact_ai_mobile/services/api_service.dart';
import 'package:transact_ai_mobile/services/pin_service.dart';
import 'package:transact_ai_mobile/services/sms_backlog.dart';
import 'package:transact_ai_mobile/services/sms_consent.dart';

import 'phase2_http.dart' show MemoryStore;

class _LostReply extends http.BaseClient {
  final inner = http.Client();
  int writes = 0;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    final response = await inner.send(request);
    if (request.url.path == '/classify' && ++writes == 73) {
      await response.stream.drain<void>();
      throw TimeoutException('Simulate a lost reply after commit');
    }
    return response;
  }

  @override
  void close() => inner.close();
}

void main() {
  test(
    '150 tied alerts, lost reply, restart, paging and account isolation',
    () async {
      const port = int.fromEnvironment('PHASE12_TEST_PORT');
      expect(port, inInclusiveRange(1, 65535));
      final origin = Uri.parse('http://127.0.0.1:$port');
      final transport = _LostReply();
      addTearDown(transport.close);
      final store = MemoryStore();
      var alice = ApiService(store, origin, client: transport);
      final bob = ApiService(MemoryStore(), origin, client: transport);
      const password = 'Fixture-password-123!';
      await alice.signup(
        'Alice',
        'alice@example.test',
        '+12025550101',
        password,
      );
      await bob.signup('Bob', 'bob@example.test', '+12025550102', password);
      final owner = (await alice.me())['id'] as String;
      final when = DateTime(2025, 11, 1, 0, 0).millisecondsSinceEpoch;
      final start = when - 1;
      SharedPreferences.setMockInitialValues({SmsConsent.key: '$owner|$start'});
      final rows = <List<dynamic>>[
        for (var id = 1; id <= 150; ++id)
          [
            id,
            when,
            switch (id % 3) {
              0 =>
                'A/c XX1234 debited INR 150 at Swiggy. Avl Bal INR 900. Never share your PIN.',
              1 =>
                'Your card was charged INR 150 at Swiggy. Payment due date is 15 Jan.',
              _ => 'A/c XX1234 debited INR 150 at Amazon. Never share OTP.',
            },
          ],
        [151, when, 'OTP 456789 for paid INR 150 via UPI'],
        [152, when, 'UPI payment of INR 300 failed'],
      ];
      Future<bool> scan() => SmsBacklog(
        client: alice,
        owner: owner,
        start: start,
        allowed: () => SmsConsent.matches(owner, start),
        notify: (_) async {},
        read: (who, grant, date, id) async {
          expect(who, owner);
          expect(grant, start);
          return rows
              .where((r) => r[1] > date || (r[1] == date && r[0] > id))
              .take(100)
              .toList();
        },
      ).run();

      expect(await scan(), isTrue);
      expect((await alice.getSummary())['total_transactions'], 73);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString(PinService.checkpointKey), endsWith('|72'));
      SharedPreferences.setMockInitialValues({
        for (final key in prefs.getKeys()) key: prefs.get(key)!,
      });
      alice = ApiService(store, origin, client: transport);
      expect(await alice.restore(), isTrue);
      expect(await scan(), isFalse);
      expect(await scan(), isFalse);
      expect(transport.writes, 151);
      final month = DateTime(2025, 11);
      final totals = await alice.getSummary(month: month);
      expect(totals['total_transactions'], 150);
      expect(totals['total_spent'], 22500);
      expect((await bob.getSummary(month: month))['total_transactions'], 0);
      expect((await bob.getTransactions())['available_months'], isEmpty);
      String? cursor;
      final ids = <String>{};
      for (var page = 0; page < 5; page++) {
        final data = await alice.getTransactions(
          month: month,
          limit: 30,
          after: cursor,
        );
        expect(data['available_months'], ['2025-11']);
        for (final row in data['results'] as List) {
          expect(ids.add(row['id'] as String), isTrue);
          expect(row['raw_text'], '[not retained]');
        }
        cursor = data['next_cursor'] as String?;
      }
      expect(cursor, isNull);
      expect(ids, hasLength(150));
    },
    timeout: const Timeout(Duration(minutes: 2)),
  );
}
