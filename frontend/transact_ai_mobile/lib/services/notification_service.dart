import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter/material.dart';
import 'transaction_notice.dart';

class NotificationService {
  NotificationService._();
  static final NotificationService instance = NotificationService._();

  final FlutterLocalNotificationsPlugin _plugin =
      FlutterLocalNotificationsPlugin();

  bool _initialized = false;

  /// Call once from main() after Firebase.initializeApp()
  Future<void> initialize({bool requestPermission = true}) async {
    if (_initialized) return;

    const androidSettings =
        AndroidInitializationSettings('@mipmap/ic_launcher');

    const initSettings = InitializationSettings(
      android: androidSettings,
    );

    await _plugin.initialize(
      initSettings,
      onDidReceiveNotificationResponse: (details) {
        // Handle notification tap if needed
        debugPrint('Notification tapped: ${details.payload}');
      },
    );

    // Request permission on Android 13+
    if (requestPermission) {
      await _plugin
          .resolvePlatformSpecificImplementation<
              AndroidFlutterLocalNotificationsPlugin>()
          ?.requestNotificationsPermission();
    }

    _initialized = true;
  }

  // Order cancellation after any in-flight show(), so a delayed platform
  // callback cannot put the old account's notification back on screen.
  Future<void> _pending = Future.value();

  Future<void> _enqueue(Future<void> Function() operation) {
    final next = _pending.then((_) => operation());
    _pending = next.catchError((Object error) {
      debugPrint('Transaction notification operation failed: ${error.runtimeType}');
    });
    return _pending;
  }

  Future<void> clearSession() => _enqueue(_plugin.cancelAll);

  Future<void> showTransaction(Map<String, dynamic> result) {
    if (result['status'] != 'saved' || result['duplicate'] == true) {
      return Future.value();
    }
    final notice = transactionNotice(result);
    // Distinct payments in one SMS sync can arrive in the same second.
    final id = (result['id'] as String).hashCode & 0x7fffffff;
    return _enqueue(() async {
      if (!_initialized) await initialize();
      const details = AndroidNotificationDetails(
        'transactai_classification',
        'Transaction Alerts',
        channelDescription: 'Notifications when a banking SMS is classified',
        importance: Importance.high,
        priority: Priority.high,
        visibility: NotificationVisibility.private,
        icon: '@mipmap/ic_launcher',
        color: Color(0xFF10B981),
      );
      await _plugin.show(id, notice.title, notice.body,
          const NotificationDetails(android: details));
    });
  }
}
