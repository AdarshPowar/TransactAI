import 'package:shared_preferences/shared_preferences.dart';

import 'api_service.dart';
import 'pin_service.dart';
import 'sms_service.dart';

/// One bounded scan for a single consent grant. The checkpoint always points
/// to the last resolved provider row, including rows rejected on the device.
class SmsBacklog {
  SmsBacklog({
    required this.client,
    required this.owner,
    required this.start,
    required this.allowed,
    required this.notify,
    this.read = SmsService.page,
    this.budget = const Duration(seconds: 45),
  });

  final ApiService client;
  final String owner;
  final int start;
  final Future<bool> Function() allowed;
  final Future<void> Function(Map<String, dynamic>) notify;
  final Future<List<List<dynamic>>> Function(String, int, int, int) read;
  final Duration budget;
  bool changed = false;

  static bool retryable(int code) =>
      code <= 0 || code == 408 || code == 429 || code >= 500;

  /// True asks Android to reschedule. A retry never skips the failed row.
  Future<bool> run() async {
    final clock = Stopwatch()..start();
    if (start <= 0 || !await allowed()) return false;
    final prefs = await SharedPreferences.getInstance();
    final grant = '$owner|$start';
    final value = prefs.getString(PinService.checkpointKey)?.split('|');
    var date = start;
    var id = 0;
    if (value != null &&
        value.length == 4 &&
        value[0] == owner &&
        value[1] == '$start') {
      final time = int.tryParse(value[2]);
      final row = int.tryParse(value[3]);
      if (time != null &&
          time > start &&
          time <= DateTime.now().millisecondsSinceEpoch &&
          row != null &&
          row > 0) {
        date = time;
        id = row;
      }
    }
    final saved = await PinService.getClassifiedIds();
    final ignored = await PinService.getIgnoredIds();
    final review = await PinService.getReviewIds();
    while (await allowed()) {
      if (clock.elapsed >= budget) return true;
      final page = await read(owner, start, date, id);
      if (page.isEmpty) return false;
      for (final row in page) {
        if (!await allowed()) return false;
        if (clock.elapsed >= budget) return true;
        final nextDate = row[1] as int;
        final nextId = row[0] as int;
        if (nextDate <= start ||
            nextDate < date ||
            (nextDate == date && nextId <= id) ||
            nextId <= 0) {
          // Never loop or advance through a stale or unordered provider page.
          return true;
        }
        final alerts = SmsService.project([row], start);
        if (alerts.isNotEmpty) {
          final sms = alerts.single;
          final key = sms.id;
          if (!ignored.contains(key) &&
              !saved.contains(key) &&
              !review.contains(key)) {
            Map<String, dynamic>? result;
            // Unknown expense merchants stay local until explicitly reviewed.
            if (!RegExp(r'^Paid INR [0-9.]+$').hasMatch(sms.body)) {
              try {
                result = await client.classify(
                  sms.body,
                  eventId: key,
                  smsReceivedAt: sms.timestamp,
                  canSend: allowed,
                );
              } on ApiException catch (error) {
                if (error.statusCode == 401 || !await allowed()) return false;
                if (retryable(error.statusCode)) return true;
              } catch (_) {
                // A timeout may follow a commit. Retry with the same event ID.
                return true;
              }
            }
            if (!await allowed()) return false;
            if (result?['status'] == 'saved') {
              await PinService.markClassified(key);
              saved.add(key);
              changed = true;
              if (!await allowed()) return false;
              await notify(result!);
            } else if (result?['status'] == 'ignored') {
              await PinService.markIgnored(key);
              ignored.add(key);
            } else {
              await PinService.markForReview(key, rowId: nextId);
              review.add(key);
            }
          }
        }
        if (!await allowed()) return false;
        if (!await prefs.setString(
          PinService.checkpointKey,
          '$grant|$nextDate|$nextId',
        )) {
          return true;
        }
        date = nextDate;
        id = nextId;
      }
    }
    return false;
  }
}
