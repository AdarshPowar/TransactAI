import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'pin_service.dart';

/// Version the disclosure. An old inbox cursor or an Android permission is
/// never evidence of consent. Read disk again across Flutter engine isolates.
class SmsConsent {
  static const key = 'transactai_sms_opt_in_v1';
  static final enabled = ValueNotifier<bool>(false);
  static bool _disabling = false;

  static Future<({String owner, int start})?> read() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    if (_disabling) return null;
    final items = prefs.getString(key)?.split('|');
    if (items == null || items.length != 2 || items.first.isEmpty) return null;
    final start = int.tryParse(items.last);
    if (start == null ||
        start <= 0 ||
        start > DateTime.now().millisecondsSinceEpoch) {
      return null;
    }
    return (owner: items.first, start: start);
  }

  static Future<bool> matches(String owner, int start) async =>
      await read() == (owner: owner, start: start);

  static Future<void> grant(String owner) async {
    if (owner.isEmpty || owner.contains('|')) {
      throw ArgumentError('Invalid owner');
    }
    await PinService.clearInbox();
    final prefs = await SharedPreferences.getInstance();
    final start = DateTime.now().millisecondsSinceEpoch;
    if (!await prefs.setString(key, '$owner|$start')) {
      throw StateError('Could not save consent.');
    }
    enabled.value = true;
  }

  static Future<void> revoke() async {
    _disabling = true;
    enabled.value = false;
    final prefs = await SharedPreferences.getInstance();
    if (!await prefs.remove(key)) {
      throw StateError(
        'Could not turn off import. Revoke SMS access in Android settings.',
      );
    }
    _disabling = false;
    await PinService.clearInbox();
  }
}
