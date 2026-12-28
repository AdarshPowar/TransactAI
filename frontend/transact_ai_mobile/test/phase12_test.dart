import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:transact_ai_mobile/screens/classify_screen.dart';
import 'package:transact_ai_mobile/screens/dashboard_screen.dart';
import 'package:transact_ai_mobile/services/api_service.dart';
import 'package:transact_ai_mobile/services/pin_service.dart';
import 'package:transact_ai_mobile/services/sms_backlog.dart';
import 'package:transact_ai_mobile/services/sms_consent.dart';
import 'package:transact_ai_mobile/services/sms_projection.dart';
import 'package:transact_ai_mobile/services/sms_service.dart';

class _Session implements SessionStore {
  @override
  Future<String?> read() async =>
      '{"access_token":"test","refresh_token":"test"}';
  @override
  Future<void> write(String? value) async {}
}

Future<ApiService> client(
  Future<http.Response> Function(http.Request) send,
) async {
  final service = ApiService(
    _Session(),
    Uri.parse('https://example.test'),
    client: MockClient(send),
  );
  await service.restore();
  return service;
}

http.Response ok(Map data) => http.Response(jsonEncode(data), 200);
const start = 1700000000000;
const debit = 'A/c XX1234 debited INR 150 at Swiggy.';
const saved = {
  'status': 'saved',
  'amount': 150,
  'category': 'Food',
  'transaction_type': 'expense',
  'confidence': 0.96,
  'id': 'txn',
};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(
    () => SharedPreferences.setMockInitialValues({
      SmsConsent.key: 'alice|$start',
    }),
  );

  test(
    'warning footers retain postings but OTPs and balances never reach HTTP',
    () async {
      final bodies = <Map>[];
      final api = await client((r) async {
        bodies.add(jsonDecode(r.body) as Map);
        return ok(saved);
      });
      final messages = [
        '$debit Avl Bal INR 900. Never share your PIN.',
        'Your card was charged INR 150 at Swiggy. Payment due date is 15 Jan.',
        'A/c XX1234 debited INR 150 at Amazon. UTR 9876543210. Never share OTP.',
        'OTP 456789 for INR 150 paid via UPI. Never share OTP.',
        'OTP456789 for INR 150 paid via UPI. Never share OTP.',
        'Your card was not charged INR 150 at Swiggy. Never share OTP.',
        '$debit Never share your OTP 123456.',
        '$debit PIN 3333. Never share OTP.',
        'Payment failed INR 150 debited. Never share your PIN.',
        'Card payment INR 150 paid pending. Payment due date is 15 Jan.',
        'UPI payment due INR 150. Never share OTP.',
        'A/c debited INR 150 at Swiggy or INR 12 at Uber.',
        'Card charged INR 150. Payment due date is 15 Jan. OTP 234567',
      ];
      final projections = SmsService.project([
        for (var i = 0; i < messages.length; i++)
          [i + 1, start + i + 1, messages[i]],
        [77, start, debit],
      ], start);
      expect(projections, hasLength(3));
      for (final sms in projections) {
        await api.classify(
          sms.body,
          eventId: sms.id,
          smsReceivedAt: sms.timestamp,
        );
      }
      expect(bodies.map((b) => b['message']), [
        'Paid INR 150 at Amazon',
        'Paid INR 150 at Swiggy',
        'Paid INR 150 at Swiggy',
      ]);
      for (final b in bodies) {
        expect(b.keys.toSet(), {'message', 'event_id', 'sms_received_at'});
        expect(
          b['event_id'],
          matches(RegExp(r'^(bank-sha256:)?[0-9a-f]{64}$')),
        );
        expect(jsonEncode(b), isNot(contains('9876543210')));
      }
      expect(bodies.first['event_id'], startsWith('bank-sha256:'));
      expect(
        SmsProjection.parse('Paid INR 150')!.eventId,
        isNot(SmsProjection.parse('Paid INR 150')!.eventId),
      );
    },
  );

  testWidgets(
    'retry and correction reuse one ID, New entry starts a fresh payment',
    (tester) async {
      final requests = <Map>[];
      final api = await client((r) async {
        if (r.url.path == '/add-category') return ok({});
        requests.add(jsonDecode(r.body) as Map);
        if (requests.length == 1) return http.Response('busy', 503);
        if (r.url.path == '/manual-category') {
          return ok({
            ...saved,
            'status': 'saved_with_feedback',
            'category': 'Dining',
            'duplicate': true,
          });
        }
        return ok(saved);
      });
      await tester.pumpWidget(
        MaterialApp(
          home: ClassifyScreen(client: api, onAddTransaction: (_) {}),
        ),
      );
      const text = 'Paid INR 150 at Swiggy';
      Future<void> tap(String label) async {
        await tester.ensureVisible(find.text(label));
        await tester.tap(find.text(label));
        await tester.pumpAndSettle();
      }

      await tester.enterText(find.byType(TextField), text);
      await tap('Classify with AI');
      await tap('Classify with AI');
      await tap('Change category');
      await tester.enterText(find.byType(TextField).last, 'Dining');
      await tap('Save correction');
      expect(find.text('Category saved'), findsOneWidget);
      await tap('New entry');
      await tester.enterText(find.byType(TextField), text);
      await tap('Classify with AI');
      expect(requests, hasLength(4));
      expect(requests.take(3).map((r) => r['event_id']).toSet(), hasLength(1));
      expect(
        requests.take(3).map((r) => r['sms_received_at']).toSet(),
        hasLength(1),
      );
      expect(
        requests.first['sms_received_at'],
        matches(RegExp(r'[+-]\d\d:\d\d$')),
      );
      expect(requests.last['event_id'], isNot(requests.first['event_id']));
      expect(requests[2]['category'], 'Dining');
    },
  );

  testWidgets(
    'month picker, monthly totals and a page retry preserve existing rows',
    (tester) async {
      var attempts = 0;
      final urls = <Uri>[];
      final api = await client((r) async {
        urls.add(r.url);
        final params = r.url.queryParameters;
        final oct = params['month'] == '10';
        if (r.url.path != '/transactions') {
          return ok({
            'total_transactions': oct ? 5 : 36,
            'total_spent': oct ? 50 : 360,
          });
        }
        if (params['after'] != null && ++attempts == 1) {
          return http.Response('busy', 503);
        }
        return ok({
          'available_months': ['2025-11', '2025-10'],
          'next_cursor': params['after'] == null && !oct ? 'next' : null,
          'results': [
            {
              'receiver': oct
                  ? 'October shop'
                  : params['after'] == null
                  ? 'First shop'
                  : 'Last shop',
              'amount': 10,
              'category': 'Food',
            },
          ],
        });
      });
      await tester.pumpWidget(
        MaterialApp(
          home: DashboardScreen(
            client: api,
            transactions: const [],
            onUpdateTransaction: (_) {},
            onSync: () {},
            onLogout: () {},
            activeAvatarIndex: 0,
            onAvatarChanged: (_) {},
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Total spent · All time'), findsOneWidget);
      for (final label in ['Load more transactions', 'Retry loading more']) {
        await tester.ensureVisible(find.text(label));
        await tester.tap(find.text(label));
        await tester.pumpAndSettle();
        expect(find.text('First shop'), findsOneWidget);
      }
      expect(find.text('Last shop'), findsOneWidget);
      await tester.tap(find.text('All'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Oct 2025'));
      await tester.pumpAndSettle();
      expect(find.text('Total spent · Oct 2025'), findsOneWidget);
      expect(find.text('₹50.00'), findsOneWidget);
      expect(find.text('5 transactions in Oct 2025'), findsOneWidget);
      expect(find.text('October shop'), findsOneWidget);
      expect(find.text('Last shop'), findsNothing);
      expect(
        urls.where((u) => u.queryParameters['after'] == 'next'),
        hasLength(2),
      );
      for (final path in ['/insights/monthly', '/transactions']) {
        expect(
          urls.any(
            (u) =>
                u.path == path &&
                u.queryParameters['year'] == '2025' &&
                u.queryParameters['month'] == '10' &&
                !u.queryParameters.containsKey('after'),
          ),
          isTrue,
        );
      }
    },
  );

  test(
    '150 offline payments, tied rows, lost response, restart and replay',
    () async {
      final committed = <String>{};
      var calls = 0;
      final api = await client((r) async {
        final id = jsonDecode(r.body)['event_id'] as String;
        final duplicate = !committed.add(id);
        if (++calls == 73) throw TimeoutException('commit response lost');
        return ok({...saved, 'duplicate': duplicate});
      });
      final rows = <List<dynamic>>[
        for (var id = 1; id <= 150; id++) [id, start + 1, debit],
        [151, start + 1, 'Your OTP 456789 for INR 11 paid UPI'],
        [152, start + 1, 'UPI payment of INR 150 failed'],
        [153, start + 2, 'A/c debited INR 40 at Private Unlisted Shop'],
      ];
      final cursors = <int>[];
      Future<bool> scan() => SmsBacklog(
        client: api,
        owner: 'alice',
        start: start,
        allowed: () => SmsConsent.matches('alice', start),
        notify: (_) async {},
        read: (owner, since, time, id) async {
          expect(owner, 'alice');
          expect(since, start);
          cursors.add(id);
          return rows
              .where((r) => r[1] > time || (r[1] == time && r[0] > id))
              .take(100)
              .toList();
        },
      ).run();
      expect(await scan(), isTrue);
      final prefs = await SharedPreferences.getInstance();
      expect(
        prefs.getString(PinService.checkpointKey),
        'alice|$start|1700000000001|72',
      );
      // Discard Flutter's cache and reconstruct state only from persisted values.
      SharedPreferences.setMockInitialValues({
        for (final key in prefs.getKeys()) key: prefs.get(key)!,
      });
      expect(await scan(), isFalse);
      expect(await scan(), isFalse);
      expect(cursors, [0, 72, 153, 153]);
      expect(committed, hasLength(150));
      expect(calls, 151);
      expect(await PinService.getClassifiedIds(), hasLength(150));
      expect(await PinService.pendingRows(), [153]);
      final done = await SharedPreferences.getInstance();
      for (final key in done.getKeys()) {
        expect(done.get(key).toString(), isNot(contains('INR')));
      }
      await PinService.markClassified((await PinService.getReviewIds()).single);
      expect(await PinService.pendingRows(), isEmpty);
      await SmsConsent.revoke();
      expect(done.getString(PinService.checkpointKey), isNull);
    },
  );

  test(
    'all-filtered page advances, duplicate references save once, 429 pauses',
    () async {
      var calls = 0;
      final api = await client(
        (r) async => ++calls == 1 ? http.Response('busy', 429) : ok(saved),
      );
      final rows = <List<dynamic>>[
        for (int i = 1; i <= 100; i++)
          [i, start + 1, 'OTP 123456 INR 20 paid via UPI'],
        [101, start + 1, '$debit UTR 9876543210'],
        [102, start + 1, '$debit UTR 9876543210. Never share OTP.'],
      ];
      Future<bool> scan() => SmsBacklog(
        client: api,
        owner: 'alice',
        start: start,
        allowed: () => SmsConsent.matches('alice', start),
        notify: (_) async {},
        read: (_, _, _, id) async => rows.skip(id).take(100).toList(),
      ).run();
      expect(await scan(), isTrue);
      expect(
        (await SharedPreferences.getInstance()).getString(
          PinService.checkpointKey,
        ),
        endsWith('|100'),
      );
      expect(await scan(), isFalse);
      expect(calls, 2);
      expect(await PinService.getClassifiedIds(), hasLength(1));
    },
  );

  test(
    'permission withdrawal, revocation and account switch stop old scans',
    () async {
      var access = true;
      var calls = 0;
      final api = await client((r) async {
        ++calls;
        access = false;
        return ok(saved);
      });
      Future<bool> scan() => SmsBacklog(
        client: api,
        owner: 'alice',
        start: start,
        allowed: () async => access && await SmsConsent.matches('alice', start),
        notify: (_) async {
          fail('no post-revocation notice');
        },
        read: (_, _, _, _) async => [
          [1, start + 1, debit],
          [2, start + 1, debit],
        ],
      ).run();
      expect(await scan(), isFalse);
      expect(calls, 1);
      expect(await PinService.getClassifiedIds(), isEmpty);
      expect(
        (await SharedPreferences.getInstance()).getString(
          PinService.checkpointKey,
        ),
        isNull,
      );
      access = true;
      await SmsConsent.revoke();
      await SmsConsent.grant('bob');
      expect(await scan(), isFalse);
      expect(calls, 1);
      expect(await PinService.getClassifiedIds(), isEmpty);
    },
  );
}
