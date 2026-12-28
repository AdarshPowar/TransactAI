import 'dart:async';
import 'dart:isolate';
import 'dart:ui';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'sms_consent.dart';
import 'sms_backlog.dart';

import '../models/transaction.dart';
import 'api_service.dart';
import 'app_api.dart';
import 'notification_service.dart';
import 'pin_service.dart';
import 'sms_service.dart';

/// Only the isolate owning the current session may rotate its refresh token.
/// If the app is alive the job delegates to it instead of reading tokens again.
class SmsSync {
  static const _ui = 'transactai.sms.ui';
  static const _background = 'transactai.sms.headless';
  static const _channel = MethodChannel('transactai/sms_worker');
  static ReceivePort? _listener;
  static Future<void> _tail = Future.value();

  static Future<void> attach(Future<bool> Function() scan) async {
    final listener = ReceivePort();
    _listener = listener;
    IsolateNameServer.removePortNameMapping(_ui);
    IsolateNameServer.registerPortWithName(listener.sendPort, _ui);
    listener.listen((message) async {
      if (message is SendPort) message.send(await scan());
    });
    // If a cold job started first, wait for its store writes before restore.
    final running = IsolateNameServer.lookupPortByName(_background);
    if (running != null) {
      final ack = ReceivePort();
      running.send(ack.sendPort);
      try {
        await ack.first.timeout(
          const Duration(seconds: 20),
          onTimeout: () => null,
        );
      } finally {
        ack.close();
      }
    }
  }

  static void detach() {
    IsolateNameServer.removePortNameMapping(_ui);
    _listener?.close();
    _listener = null;
  }

  static Future<void> worker() async {
    WidgetsFlutterBinding.ensureInitialized();
    bool retry = true;
    final waiting = <SendPort>[];
    final owned = ReceivePort();
    final locked = IsolateNameServer.registerPortWithName(
      owned.sendPort,
      _background,
    );
    owned.listen((port) {
      if (port is SendPort) waiting.add(port);
    });
    try {
      if (!locked) return;
      final ui = IsolateNameServer.lookupPortByName(_ui);
      if (ui != null) {
        final reply = ReceivePort();
        try {
          ui.send(reply.sendPort);
          retry =
              await reply.first.timeout(
                const Duration(seconds: 75),
                onTimeout: () => true,
              ) !=
              false;
        } finally {
          reply.close();
        }
      } else if (await SmsConsent.read() == null || !await api.restore()) {
        retry = false;
      } else {
        await NotificationService.instance.initialize(requestPermission: false);
        api.onSessionExpired = () {
          unawaited(SmsConsent.revoke());
          unawaited(NotificationService.instance.clearSession());
        };
        retry = await sync(background: true);
      }
    } catch (_) {
      retry = true;
    } finally {
      if (locked) IsolateNameServer.removePortNameMapping(_background);
      for (final waiter in waiting) {
        waiter.send(true);
      }
      owned.close();
      await _channel.invokeMethod<void>('finished', retry);
    }
  }

  /// Serialize foreground, resume, timer and broadcast scans. Re-read the
  /// inbox on each queued scan in case another SMS arrived while uploading.
  static Future<bool> sync({
    required bool background,
    void Function(List<SmsAlert> alerts, bool changed)? publish,
  }) {
    final generation = api.sessionVersion;
    final result = _tail.then((_) async {
      if (api.sessionVersion != generation) return false;
      try {
        return await _scan(generation, background, publish);
      } on ApiException catch (error) {
        return SmsBacklog.retryable(error.statusCode);
      } catch (_) {
        return true;
      }
    });
    _tail = result.then<void>((_) {});
    return result;
  }

  static Future<bool> _scan(
    int generation,
    bool background,
    void Function(List<SmsAlert>, bool)? publish,
  ) async {
    bool active() => api.sessionVersion == generation;
    final consent = await SmsConsent.read();
    if (consent == null || !active()) return false;
    if (!await SmsService.hasAccess(request: false)) {
      if (active()) await SmsConsent.revoke();
      return false;
    }
    final owner = (await api.me())['id'] as String;
    if (!active()) return false;
    final start = consent.start;
    Future<bool> allowed() async =>
        active() &&
        await SmsConsent.matches(owner, start) &&
        await SmsService.hasAccess(request: false) &&
        active();
    if (owner != consent.owner || !await allowed()) return false;
    SmsConsent.enabled.value = true;

    final backlog = SmsBacklog(
      client: api,
      owner: owner,
      start: start,
      allowed: allowed,
      notify: NotificationService.instance.showTransaction,
    );
    final retry = await backlog.run();
    if (publish != null && await allowed()) {
      final recent = await SmsService.fetchIncomingSms(owner, start);
      final saved = await PinService.getClassifiedIds();
      final ignored = await PinService.getIgnoredIds();
      final feed = [
        for (final sms in recent)
          if (!ignored.contains(sms.id))
            sms.copyWith(isClassified: saved.contains(sms.id)),
      ];
      if (await allowed()) publish(feed, backlog.changed);
    }
    return retry;
  }
}
