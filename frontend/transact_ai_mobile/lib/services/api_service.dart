import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'sms_projection.dart';

/// A token pair is persisted as one value so a rotation cannot mix sessions.
abstract interface class SessionStore {
  Future<String?> read();
  Future<void> write(String? value);
}

class _Tokens {
  const _Tokens(this.access, this.refresh);
  final String access;
  final String refresh;

  factory _Tokens.parse(Map<String, dynamic> data) {
    final access = data['access_token'];
    final refresh = data['refresh_token'];
    if (access is! String || access.isEmpty || refresh is! String || refresh.isEmpty) {
      throw const FormatException('Incomplete backend session');
    }
    return _Tokens(access, refresh);
  }

  String encode() => jsonEncode({'access_token': access, 'refresh_token': refresh});
}

class ApiService {
  ApiService(this.store, this.origin, {http.Client? client}) : _client = client ?? http.Client();

  final SessionStore store;
  final Uri origin;
  final http.Client _client;
  static const _auth = '/auth/auth';
  _Tokens? _tokens;
  int _generation = 0;
  int get sessionVersion => _generation;
  void Function()? onSessionExpired;

  // Serialize mutations of the single secure-storage record. Ordinary API calls
  // can run concurrently. Two 401s for the same pair consume its refresh token once.
  Future<void> _pending = Future.value();
  Future<T> _serialize<T>(Future<T> Function() operation) {
    final result = _pending.then((_) => operation());
    _pending = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  Future<bool> restore() => _serialize(() async {
    final value = await store.read();
    if (value == null) return false;
    try {
      final data = jsonDecode(value);
      if (data is! Map<String, dynamic>) throw const FormatException();
      _tokens = _Tokens.parse(data);
      return true;
    } on FormatException {
      await _clear();
      return false;
    }
  });

  Future<void> _clear() async {
    _tokens = null;
    await store.write(null);
  }

  Future<void> _save(Map<String, dynamic> response) async {
    final tokens = _Tokens.parse(response);
    await store.write(tokens.encode());
    _tokens = tokens;
  }

  Future<Map<String, dynamic>> _send(String path, {Map<String, dynamic>? body,
      Map<String, String>? query, String? access}) async {
    final uri = origin.resolve(path).replace(queryParameters: query);
    final headers = {'Content-Type': 'application/json', if (access != null) 'Authorization': 'Bearer $access'};
    final response = await (body == null
        ? _client.get(uri, headers: headers)
        : _client.post(uri, headers: headers, body: jsonEncode(body)))
        .timeout(const Duration(seconds: 15));
    if (response.statusCode < 200 || response.statusCode >= 300) {
      Object? detail;
      try {
        detail = (jsonDecode(response.body) as Map)['detail'];
      } on FormatException {
        // Proxies can return an HTML error page.
      } on TypeError {
        // An error response can also be a JSON list.
      }
      if (detail is List) {
        detail = detail.whereType<Map>().map((item) => item['msg']).join('. ');
      }
      throw ApiException(statusCode: response.statusCode,
          message: detail is String && detail.isNotEmpty ? detail : 'Request failed (${response.statusCode})');
    }
    return jsonDecode(response.body) as Map<String, dynamic>;
  }

  void _guard(int generation) {
    if (generation != _generation) throw _signInRequired;
  }

  Future<void> _authenticate(String path, Map<String, dynamic> data) {
    final generation = ++_generation;
    return _serialize(() async {
      _guard(generation);
      if (_tokens != null) await _logoutCurrent();
      final result = await _send('$_auth/$path', body: data);
      _guard(generation);
      await _save(result);
    });
  }

  Future<void> login(String email, String password) =>
      _authenticate('login', {'email': email.trim(), 'password': password});

  Future<void> signup(String name, String email, String phone, String password) =>
      _authenticate('signup', {'name': name.trim(), 'email': email.trim(), 'phone': phone.trim(), 'password': password});

  Future<void> _rotate(_Tokens previous) async {
    try {
      final response = await _send('$_auth/refresh', body: {'refresh_token': previous.refresh});
      await _save(response);
    } on ApiException catch (error) {
      if (error.statusCode == 401) {
        ++_generation;
        try {
          await _clear();
        } finally {
          onSessionExpired?.call();
        }
      }
      rethrow;
    }
  }

  Future<Map<String, dynamic>> _request(String path, {Map<String, dynamic>? body,
      Map<String, String>? query, Future<bool> Function()? canSend}) async {
    final generation = _generation;
    Future<Map<String, dynamic>> attempt(_Tokens pair) async {
      if (canSend != null && !await canSend()) {
        throw const ApiException(statusCode: 403, message: 'SMS import stopped.');
      }
      _guard(generation);
      return _send(path, body: body, query: query, access: pair.access);
    }
    await _pending;
    _guard(generation);
    final sent = _tokens ?? (throw _signInRequired);
    try {
      final response = await attempt(sent);
      _guard(generation);
      return response;
    } on ApiException catch (error) {
      _guard(generation);
      if (error.statusCode != 401) rethrow;
    }
    await _serialize(() async {
      _guard(generation);
      if (identical(_tokens, sent)) await _rotate(sent);
    });
    _guard(generation);
    final current = _tokens ?? (throw _signInRequired);
    final response = await attempt(current);
    _guard(generation);
    return response;
  }

  Future<void> logout() {
    ++_generation;
    return _serialize(_logoutCurrent);
  }

  Future<void> _logoutCurrent() async {
    final previous = _tokens;
    try {
      if (previous == null) return;
      Future<void> revoke(_Tokens pair) async {
        await _send('$_auth/logout', access: pair.access, body: {'refresh_token': pair.refresh});
      }
      try {
        await revoke(previous);
      } on ApiException catch (error) {
        if (error.statusCode != 401) rethrow;
        await _rotate(previous);
        await revoke(_tokens!);
      }
    } finally {
      await _clear();
    }
  }

  Future<void> deleteAccount(String password) async {
    final result = await _request('$_auth/delete-account', body: {
      'password': password, 'confirmation': 'DELETE',
    });
    if (result['status'] != 'deleted') throw const FormatException('Deletion unconfirmed');
    ++_generation;
    await _serialize(_clear);
  }

  Map<String, dynamic> _projection(String message, String? eventId, DateTime? received) {
    final data = SmsProjection.parse(message, eventId: eventId);
    if (data == null) {
      throw const ApiException(statusCode: 422, message:
          'No supported completed payment found. Try “Paid INR 150 at Swiggy” or “INR 500 credited”.');
    }
    return {
      'message': data.description,
      if (data.eventId != null) 'event_id': data.eventId,
      if (received != null) 'sms_received_at': _smsTimestamp(received),
    };
  }

  Future<Map<String, dynamic>> classify(String message, {String? eventId, DateTime? smsReceivedAt,
      Future<bool> Function()? canSend}) async =>
      _request('/classify', body: _projection(message, eventId, smsReceivedAt), canSend: canSend);
  Future<Map<String, dynamic>> manualCategory({required String message, required String category,
      required double amount, String? eventId, DateTime? smsReceivedAt}) async =>
      _request('/manual-category', body: {
        ..._projection(message, eventId, smsReceivedAt), 'category': category, 'amount': amount,
      });
  Future<Map<String, dynamic>> addCategory(String category) => _request('/add-category', body: {'category': category});
  Map<String, String> _period(DateTime month) =>
      {'year': month.year.toString(), 'month': month.month.toString()};
  Future<Map<String, dynamic>> getTransactions({
    String? category, int limit = 50, DateTime? month, String? after,
  }) => _request('/transactions', query: {
    'limit': limit.toString(),
    if (category != null && category.isNotEmpty) 'category': category,
    if (month != null) ..._period(month),
    'after': ?after,
  });
  Future<Map<String, dynamic>> getSummary({DateTime? month}) =>
      month == null ? _request('/summary') : _request('/insights/monthly', query: _period(month));
  Future<Map<String, dynamic>> retrainModel() => _request('/retrain-model', body: {});
  Future<Map<String, dynamic>> me() => _request('$_auth/me');
}

// Dart omits the UTC offset on local ISO timestamps. Include the offset in
// effect when this SMS arrived, even if today's offset is different.
String _smsTimestamp(DateTime date) {
  if (date.isUtc) return date.toIso8601String();
  final offset = date.timeZoneOffset.inMinutes;
  final hours = (offset.abs() ~/ 60).toString().padLeft(2, '0');
  final minutes = (offset.abs() % 60).toString().padLeft(2, '0');
  return "${date.toIso8601String()}${offset < 0 ? '-' : '+'}$hours:$minutes";
}

const _signInRequired = ApiException(statusCode: 401, message: 'Sign in to access your account.');

class ApiException implements Exception {
  const ApiException({required this.statusCode, required this.message});
  final int statusCode;
  final String message;
  String get userMessage => message;
  @override
  String toString() => message;
}
