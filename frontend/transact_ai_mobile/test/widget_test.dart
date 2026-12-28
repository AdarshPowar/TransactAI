import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:transact_ai_mobile/services/sms_consent.dart';
import 'package:transact_ai_mobile/services/notification_service.dart';
import 'package:transact_ai_mobile/main.dart';

void main() {
  testWidgets('App loads and displays launch screen title', (
    WidgetTester tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({});
    SharedPreferences.setMockInitialValues({});
    AndroidFlutterLocalNotificationsPlugin.registerWith();
    const notifications = MethodChannel(
      'dexterous.com/flutter/local_notifications',
    );
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(
      notifications,
      (call) async => call.method == 'initialize' ? true : null,
    );
    addTearDown(() => messenger.setMockMethodCallHandler(notifications, null));
    await NotificationService.instance.initialize(requestPermission: false);
    await tester.pumpWidget(const TransactAIApp());
    // Wait for session restoration. The launch animation repeats continuously.
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    // Verify that the title is present on the launch screen
    expect(find.text('TRANSACT AI'), findsOneWidget);
    expect(await SmsConsent.read(), isNull);
  });
}
