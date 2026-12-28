import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:flutter/services.dart';
import '../models/transaction.dart';
import 'sms_consent.dart';
import 'pin_service.dart';
import 'sms_projection.dart';

class SmsService {
  static Future<bool> hasAccess({required bool request}) async {
    if (kIsWeb || !Platform.isAndroid) return false;
    final status = await Permission.sms.status;
    if (status.isGranted) return true;
    return request && (await Permission.sms.request()).isGranted;
  }

  static Future<List<List<dynamic>>> _read(
    String method,
    String owner,
    int start,
    Map<String, dynamic> options,
  ) async {
    if (kIsWeb || !Platform.isAndroid) return [];
    if (!await SmsConsent.matches(owner, start) ||
        !await hasAccess(request: false)) {
      return [];
    }
    const channel = MethodChannel('transactai/bank_alerts');
    final messages = await channel.invokeListMethod<List<dynamic>>(method, {
      'owner': owner,
      'start': start,
      ...options,
    });
    if (messages == null ||
        !await SmsConsent.matches(owner, start) ||
        !await hasAccess(request: false)) {
      return [];
    }
    return messages;
  }

  static Future<List<List<dynamic>>> page(
    String owner,
    int start,
    int date,
    int id,
  ) => _read('page', owner, start, {'afterDate': date, 'afterId': id});

  static Future<List<SmsAlert>> fetchIncomingSms(
    String owner,
    int start,
  ) async {
    final recent = await _read('recent', owner, start, {});
    final pending = await PinService.pendingRows();
    final rows = <List<dynamic>>[...recent];
    for (var i = 0; i < pending.length; i += 100) {
      rows.addAll(
        await _read('pending', owner, start, {
          'ids': pending.skip(i).take(100).toList(),
        }),
      );
    }
    final seen = <String>{};
    return project(rows, start).where((sms) => seen.add(sms.id)).toList();
  }

  static List<SmsAlert> project(List<List<dynamic>> messages, int start) {
    if (start <= 0) return [];
    final results = <SmsAlert>[];
    for (final msg in messages) {
      final time = DateTime.fromMillisecondsSinceEpoch(msg[1] as int);
      final body = msg[2] as String? ?? '';
      if (time.millisecondsSinceEpoch <= start || !_bankSignal.hasMatch(body)) {
        continue;
      }
      final alert = SmsProjection.parse(
        body,
        eventId: 'sms-${msg[0]}-${msg[1]}',
      );
      if (alert != null) {
        results.add(
          SmsAlert(
            id: alert.eventId!,
            sender: 'Bank alert',
            body: alert.description,
            timestamp: time,
            isClassified: false,
          ),
        );
      }
    }
    results.sort((a, b) => b.timestamp.compareTo(a.timestamp));
    return results;
  }

  // Require banking context as well as a completed posting. Ordinary texts
  // such as "I paid Rs 100 at lunch" are not bank alerts.
  static final _bankSignal = RegExp(
    r'\b(?:a/c|acct|account|bank|card|upi|neft|imps|rtgs|utr|rrn|txn|atm|'
    r'available balance|avl bal|debited|credited|salary|ref no)\b',
    caseSensitive: false,
  );
}
