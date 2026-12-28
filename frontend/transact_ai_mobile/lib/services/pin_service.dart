import 'package:shared_preferences/shared_preferences.dart';

/// Handles storing and verifying the app's 4-digit PIN,
/// biometric preference, login state, and classified SMS IDs.
class PinService {
  // ── PIN ───────────────────────────────────────────────────────────────────
  static const _pinKey = 'transactai_app_pin';

  static Future<bool> hasPin() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.containsKey(_pinKey);
  }

  static Future<void> savePin(String pin) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_pinKey, pin);
  }

  static Future<bool> verifyPin(String pin) async {
    final prefs = await SharedPreferences.getInstance();
    final stored = prefs.getString(_pinKey);
    return stored == pin;
  }

  static Future<void> clearPin() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_pinKey);
  }

  // ── Biometric ─────────────────────────────────────────────────────────────
  static const _bioKey = 'transactai_biometric_enabled';

  static Future<bool> isBiometricEnabled() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getBool(_bioKey) ?? false;
  }

  static Future<void> setBiometricEnabled(bool value) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_bioKey, value);
  }

  // ── Login state fallback ──────────────────────────────────────────────────
  static const _loggedInKey = 'transactai_logged_in';

  static Future<bool> isLoggedIn() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getBool(_loggedInKey) ?? false;
  }

  static Future<void> setLoggedIn(bool value) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_loggedInKey, value);
  }

  static Future<void> clearInbox() async {
    final prefs = await SharedPreferences.getInstance();
    for (final key in ['transactai_inbox_owner', _classifiedKey, _ignoredKey,
      _reviewKey, _reviewRows, checkpointKey]) {
      await prefs.remove(key);
    }
  }

  static Future<void> clearAccount() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_pinKey);
    await prefs.remove(_bioKey);
    await prefs.remove(_loggedInKey);
    await clearInbox();
  }

  // ── Classified SMS IDs ────────────────────────────────────────────────────
  static const _classifiedKey = 'transactai_classified_ids';
  static const _ignoredKey = 'transactai_ignored_ids';

  static const _reviewKey = 'transactai_review_ids';
  static const _reviewRows = 'transactai_review_rows';
  static const checkpointKey = 'transactai_sms_position_v1';

  static Future<Set<String>> getReviewIds() async {
    final prefs = await SharedPreferences.getInstance();
    return (prefs.getStringList(_reviewKey) ?? []).toSet();
  }

  static Future<void> markForReview(String id, {int? rowId}) async {
    // Re-read older unresolved rows through the consent-gated provider.
    // No SMS content or projected amounts are written to preferences.
    if (rowId != null) {
      await _remember(_reviewRows, '$id|$rowId');
    }
    await _remember(_reviewKey, id);
  }

  static Future<List<int>> pendingRows() async {
    final prefs = await SharedPreferences.getInstance();
    final pending = await getReviewIds();
    return (prefs.getStringList(_reviewRows) ?? [])
        .map((item) => item.split('|'))
        .where((pair) => pair.length == 2 && pending.contains(pair.first))
        .map((pair) => int.tryParse(pair.last)).whereType<int>().toList();
  }

  static Future<Set<String>> getIgnoredIds() async {
    final prefs = await SharedPreferences.getInstance();
    return (prefs.getStringList(_ignoredKey) ?? []).toSet();
  }

  // Store IDs only. Never persist an OTP or message body here.
  static Future<void> markIgnored(String smsId) => _remember(_ignoredKey, smsId);

  /// Returns set of SMS IDs already classified — persists across app restarts.
  static Future<Set<String>> getClassifiedIds() async {
    final prefs = await SharedPreferences.getInstance();
    final list = prefs.getStringList(_classifiedKey) ?? [];
    return list.toSet();
  }

  /// Marks an SMS ID as classified so it won't be reclassified on reopen.
  static Future<void> markClassified(String smsId) async {
    await _remember(_classifiedKey, smsId);
    final prefs = await SharedPreferences.getInstance();
    for (final key in [_reviewKey, _reviewRows]) {
      final entries = prefs.getStringList(key) ?? [];
      final remaining = entries.where((entry) => entry.split('|').first != smsId).toList();
      if (remaining.length != entries.length) await prefs.setStringList(key, remaining);
    }
  }

  static Future<void> _remember(String key, String smsId) async {
    final prefs = await SharedPreferences.getInstance();
    final list = prefs.getStringList(key) ?? [];
    if (!list.contains(smsId)) {
      list.add(smsId);
      // Keep only last 500 IDs to avoid unbounded growth
      if (list.length > 500) list.removeRange(0, list.length - 500);
      if (!await prefs.setStringList(key, list)) throw StateError('Could not record SMS status.');
    }
  }

  /// Clears classified IDs on logout.
  static Future<void> clearClassifiedIds() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_classifiedKey);
  }
}
