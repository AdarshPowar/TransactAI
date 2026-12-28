import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:transact_ai_mobile/screens/privacy_controls.dart';
import 'package:transact_ai_mobile/services/api_service.dart';
import 'package:transact_ai_mobile/services/pin_service.dart';
import 'package:transact_ai_mobile/services/sms_consent.dart';
import 'package:transact_ai_mobile/services/sms_projection.dart';
import 'package:transact_ai_mobile/services/sms_service.dart';
import 'package:transact_ai_mobile/services/sms_sync.dart';

class _Memory implements SessionStore {
  String? value =
      '{"access_token":"synthetic","refresh_token":"synthetic-refresh"}';
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String? data) async => value = data;
}

const message =
    'A/c XX9988 debited by INR 213.25 at Swiggy. UTR 212111070809 Avl Bal Rs 6777.';
Widget page(Widget child) => MaterialApp(home: Scaffold(body: child));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() {
    SharedPreferences.setMockInitialValues({});
    SmsConsent.enabled.value = false;
  });

  test(
    'legacy inbox permission is not consent for foreground or headless scans',
    () async {
      SharedPreferences.setMockInitialValues({
        'transactai_inbox_owner': <String>['alice', '0'],
      });
      expect(await SmsConsent.read(), isNull);
      for (final background in [false, true]) {
        expect(
          await SmsSync.sync(
            background: background,
            publish: (_, _) => fail('Published without consent'),
          ),
          isFalse,
        );
      }
    },
  );

  test(
    'consent is owner-scoped, limited to new bank alerts and revocable',
    () async {
      await SmsConsent.grant('alice');
      final grant = (await SmsConsent.read())!;
      expect(await SmsConsent.matches('alice', grant.start), isTrue);
      expect(await SmsConsent.matches('bob', grant.start), isFalse);
      final alerts = SmsService.project([
        [1, grant.start - 1, message],
        [2, grant.start, message],
        [3, grant.start + 1, message],
        [4, grant.start + 2, 'I paid Rs 500 at lunch'],
        [5, grant.start + 3, 'OTP 829303 for paid INR 100 via UPI'],
      ], grant.start);
      expect(alerts.single.body, 'Paid INR 213.25 at Swiggy');
      expect(alerts.single.timestamp.millisecondsSinceEpoch, grant.start + 1);
      final replay = SmsProjection.parse(
        alerts.single.body,
        eventId: alerts.single.id,
      )!;
      expect(replay.eventId, SmsProjection.parse(message)!.eventId);
      expect(replay.description, alerts.single.body);
      await PinService.markClassified('saved');
      await PinService.markForReview('review');
      await PinService.markIgnored('ignored');
      await SmsConsent.revoke();
      expect(await SmsConsent.matches('alice', grant.start), isFalse);
      expect(SmsConsent.enabled.value, isFalse);
      expect(await PinService.getClassifiedIds(), isEmpty);
      expect(await PinService.getReviewIds(), isEmpty);
      expect(await PinService.getIgnoredIds(), isEmpty);
    },
  );

  test(
    'account cleanup removes PIN and sign-in preferences only for this app',
    () async {
      SharedPreferences.setMockInitialValues({'unrelated': 'keep'});
      await PinService.savePin('1234');
      await PinService.setLoggedIn(true);
      await PinService.setBiometricEnabled(true);
      await PinService.clearAccount();
      expect((await SharedPreferences.getInstance()).getKeys(), {'unrelated'});
    },
  );

  test(
    'salary, transfer, ATM, debit and refund have distinct minimized descriptions',
    () {
      for (final row in {
        'Salary INR 50,000 credited to A/c 5678 by Private Ltd':
            'Salary of INR 50000 credited',
        'Cash withdrawal of Rs 2000 at an ATM': 'Cash withdrawal of INR 2000',
        'Self transfer of Rs. 1,000 debited': 'Self transfer of INR 1000',
        'Paid ₹450 to Uber Trip. UPI ref 6543210123': 'Paid INR 450 at Uber',
        'Rs 350 spent at Uber Eats': 'Paid INR 350 at Uber eats',
        'Rs 850 sent to private.person@bank via UPI': 'Paid INR 850',
        'Refund of Rs 45 credited from Swiggy':
            'Refund of INR 45 credited from Swiggy',
      }.entries) {
        expect(SmsProjection.parse(row.key)?.description, row.value);
      }
    },
  );

  test(
    'bank reference digest matches Python, survives retries and separates refunds',
    () {
      final first = SmsProjection.parse(message, eventId: 'sms-1')!;
      final retry = SmsProjection.parse(
        'Rs 213.25 spent at Swiggy UPI Ref 212111070809',
        eventId: 'sms-2',
      )!;
      final refund = SmsProjection.parse(
        'Refund INR 213.25 credited UTR 212111070809',
      )!;
      expect(
        first.eventId,
        'bank-sha256:513bb1e716f443bfaf5f8c6ea753fdffb9e0074687f40d149d3e1bfa509bb66f',
      );
      expect(retry.eventId, first.eventId);
      expect(refund.eventId, isNot(first.eventId));
      final local = SmsProjection.parse('Rs 500 debited', eventId: 'raw-id')!;
      expect(local.eventId, hasLength(64));
      expect(local.eventId, isNot(contains('raw-id')));
    },
  );

  test(
    'classify and correction requests cannot include raw SMS or duplicate text fields',
    () async {
      final requests = <http.Request>[];
      final api = ApiService(
        _Memory(),
        Uri.parse('https://example.test'),
        client: MockClient((r) async {
          requests.add(r);
          return http.Response('{}', 200);
        }),
      );
      await api.restore();
      final time = DateTime.utc(2026, 12, 24);
      await api.classify(
        message,
        eventId: 'phone-9999999999',
        smsReceivedAt: time,
      );
      await api.manualCategory(
        message: message,
        eventId: 'phone-9999999999',
        smsReceivedAt: time,
        amount: 213.25,
        category: 'Dining',
      );
      expect(requests, hasLength(2));
      for (final r in requests) {
        final body = jsonDecode(r.body) as Map;
        expect(body['message'], 'Paid INR 213.25 at Swiggy');
        expect(body['sms_received_at'], time.toIso8601String());
        expect(body.keys.toSet(), {
          'message',
          'event_id',
          'sms_received_at',
          if (r.url.path == '/manual-category') ...['amount', 'category'],
        });
        for (final marker in [
          '9988',
          '212111070809',
          '6777',
          '9999999999',
          'Avl Bal',
          'UTR',
        ]) {
          expect(r.body, isNot(contains(marker)));
        }
      }
    },
  );

  test(
    'OTP, failed, pending, ambiguous and balance-only messages never reach HTTP',
    () async {
      var calls = 0;
      final api = ApiService(
        _Memory(),
        Uri.parse('https://example.test'),
        client: MockClient((r) async {
          calls++;
          return http.Response('{}', 200);
        }),
      );
      await api.restore();
      for (final source in [
        'OTP 123456 for Rs 500 paid to Uber',
        'One time passcode for Rs 400 debited',
        'Payment of INR 80 failed',
        'Rs 20 debited but declined',
        'INR 450 will be debited',
        'Refund initiated INR 250',
        'INR 150 credited pending',
        'Paid INR 20 and INR 300',
        'Rs 12,34.56 debited',
        'Account debited. Available balance INR 9800',
        'hello',
      ]) {
        await expectLater(api.classify(source), throwsA(isA<ApiException>()));
      }
      expect(calls, 0);
    },
  );

  test('revocation during token rotation stops the queued SMS retry', () async {
    await SmsConsent.grant('alice');
    final grant = (await SmsConsent.read())!;
    final paths = <String>[];
    final api = ApiService(
      _Memory(),
      Uri.parse('https://example.test'),
      client: MockClient((r) async {
        paths.add(r.url.path);
        if (r.url.path == '/auth/auth/refresh') {
          await SmsConsent.revoke();
          return http.Response(
            '{"access_token":"new","refresh_token":"rotated"}',
            200,
          );
        }
        return http.Response('{}', 401);
      }),
    );
    await api.restore();
    await expectLater(
      api.classify(
        message,
        canSend: () => SmsConsent.matches(grant.owner, grant.start),
      ),
      throwsA(
        isA<ApiException>().having((e) => e.statusCode, 'statusCode', 403),
      ),
    );
    expect(paths, ['/classify', '/auth/auth/refresh']);
  });

  for (final permission in [false, true]) {
    testWidgets('Android permission $permission follows affirmative consent', (
      tester,
    ) async {
      final events = <String>[];
      final client = ApiService(
        _Memory(),
        Uri.parse('https://example.test'),
        client: MockClient((r) async {
          events.add(r.url.path);
          return http.Response('{"id":"alice"}', 200);
        }),
      );
      await client.restore();
      await tester.pumpWidget(
        page(
          SmsControls(
            service: client,
            requestAccess: () async {
              events.add('permission');
              return permission;
            },
          ),
        ),
      );
      await tester.tap(find.text('Enable'));
      await tester.pumpAndSettle();
      expect(events, isEmpty);
      expect(await SmsConsent.read(), isNull);
      await tester.tap(find.text('I agree'));
      await tester.pumpAndSettle();
      expect(events, ['permission', if (permission) '/auth/auth/me']);
      expect((await SmsConsent.read())?.owner, permission ? 'alice' : null);
      expect(find.text(permission ? 'Turn off' : 'Enable'), findsOneWidget);
    });
  }

  testWidgets('declining disclosure leaves SMS import disabled', (
    tester,
  ) async {
    await tester.pumpWidget(page(const SmsControls()));
    await tester.tap(find.text('Enable'));
    await tester.pumpAndSettle();
    expect(find.textContaining('background'), findsOneWidget);
    expect(find.textContaining('hashed identifier'), findsOneWidget);
    await tester.tap(find.text('Not now'));
    await tester.pumpAndSettle();
    expect(await SmsConsent.read(), isNull);
    expect(find.text('Enable'), findsOneWidget);
  });

  testWidgets('privacy policy is readable offline', (tester) async {
    await tester.pumpWidget(page(const PrivacyLink()));
    await tester.tap(find.text('Privacy policy'));
    await tester.pumpAndSettle();
    expect(find.text('TransactAI Privacy Policy'), findsOneWidget);
  });

  testWidgets(
    'deletion requires password, exact confirmation and supports cancellation',
    (tester) async {
      await tester.pumpWidget(
        page(
          DeleteAccountButton(onDeleted: () => fail('Deleted without submit')),
        ),
      );
      await tester.tap(find.text('Delete account'));
      await tester.pumpAndSettle();
      final button = find.widgetWithText(FilledButton, 'Permanently delete');
      expect(tester.widget<FilledButton>(button).onPressed, isNull);
      final inputs = find.byType(TextField);
      expect(tester.widget<TextField>(inputs.first).obscureText, isTrue);
      await tester.enterText(inputs.first, 'synthetic');
      await tester.enterText(inputs.last, 'delete');
      await tester.pump();
      expect(tester.widget<FilledButton>(button).onPressed, isNull);
      await tester.enterText(inputs.last, 'DELETE');
      await tester.pump();
      expect(tester.widget<FilledButton>(button).onPressed, isNotNull);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(find.text('Delete account'), findsOneWidget);
    },
  );
}
