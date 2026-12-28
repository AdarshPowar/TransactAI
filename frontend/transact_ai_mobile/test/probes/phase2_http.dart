import 'dart:convert';
import 'dart:io';
import 'package:http/http.dart' as http;
import 'package:transact_ai_mobile/services/api_service.dart';

class MemoryStore implements SessionStore {
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String? data) async => value = data;
  String get refresh => jsonDecode(value!)['refresh_token'] as String;
}

void check(bool condition, String message) {
  if (!condition) throw StateError(message);
}

Future<void> main(List<String> args) async {
  final origin = Uri.parse('http://127.0.0.1:${int.parse(args.single)}');
  const password = 'Fixture-password-123!';
  final stores = <String, MemoryStore>{};
  final clients = <String, ApiService>{};
  late String revokedPair;
  Future<int> exchange(String token) async => (await http.post(
    origin.resolve('/auth/auth/refresh'), headers: {'Content-Type': 'application/json'},
    body: jsonEncode({'refresh_token': token}))).statusCode;

  Future<void> verifyAccount(ApiService client, String name, double amount) async {
    final profile = await client.me();
    final listing = await client.getTransactions(limit: 30);
    final summary = await client.getSummary();
    final rows = listing['results'] as List;
    check(profile['email'] == '$name@example.test' && rows.length == 1 &&
        rows.single['raw_text'] == '[not retained]' &&
        rows.single['transaction_type'] == 'expense' && rows.single['amount'] == amount &&
        summary['total_transactions'] == 1 && summary['total_spent'] == amount,
        '$name must see only their own profile, row and total');
  }

  for (final (name, phone, amount) in [('alice', '+12025550101', 12.50), ('bob', '+12025550102', 41.00)]) {
    final store = stores[name] = MemoryStore();
    await ApiService(store, origin).signup(name, '$name@example.test', phone, password);
    final old = store.refresh;
    revokedPair = store.value!;
    final client = clients[name] = ApiService(store, origin);
    check(await client.restore(), 'Session must survive client recreation');
    // The fixture expires only the access token issued at signup.
    await Future.wait([client.getTransactions(), client.getSummary()]);
    check(store.refresh != old && await exchange(old) == 401, 'Rotation must replace the pair and reject replay');
    final message = 'A/c XX1234 debited by Rs $amount at $name Store. Avl Bal Rs 10000';
    final parsed = await client.classify(message, eventId: 'sms-1');
    check(parsed['amount'] == amount && parsed['transaction_type'] == 'expense',
        'Only the transaction amount should be extracted');
    Future<Map<String, dynamic>> confirm() => client.manualCategory(
        message: message, category: 'Food', amount: amount,
        eventId: 'sms-1');
    final saved = await confirm();
    final retry = await confirm();
    check(saved['id'] == retry['id'] && retry['duplicate'] == true, 'Manual retry must be idempotent');
    stdout.writeln('$name: signup, restore, concurrent 401 recovery, old token rejection and authorized write passed');
  }
  await verifyAccount(clients['alice']!, 'alice', 12.50);
  await verifyAccount(clients['bob']!, 'bob', 41.00);
  stdout.writeln('Two accounts: own profiles, lists and totals 12.50 and 41.00 passed');

  final device = clients['alice']!;
  final alice = stores['alice']!;
  final loggedOut = alice.refresh;
  await device.logout();
  check(alice.value == null && await exchange(loggedOut) == 401, 'Logout must erase the pair and revoke that session');
  await device.login('bob@example.test', password);
  await verifyAccount(device, 'bob', 41.00);
  final secondLogin = alice.refresh;
  await device.logout();
  check(await exchange(secondLogin) == 401 && await exchange(stores['bob']!.refresh) == 200,
      'Logging out the second Bob session must preserve the original Bob session');
  stdout.writeln('Same device: Alice logout, Bob login, own data, session-specific logout passed');

  final stale = MemoryStore()..value = revokedPair;
  final expired = ApiService(stale, origin);
  var signedOut = false;
  expired.onSessionExpired = () => signedOut = true;
  check(await expired.restore(), 'Expected stored pair');
  try {
    await expired.getSummary();
    throw StateError('Invalidated session must require sign-in');
  } on ApiException catch (e) {
    check(e.statusCode == 401 && signedOut && stale.value == null, 'Invalid refresh must clear the stored session');
  }
  stdout.writeln('Rejected refresh: secure-store record cleared and reauthentication requested');

  await device.login('alice@example.test', password);
  final beforeDeletion = alice.refresh;
  try {
    await device.deleteAccount('incorrect');
    throw StateError('Deletion accepted incorrect password');
  } on ApiException catch (e) {
    check(e.statusCode == 403 && alice.refresh == beforeDeletion, 'Reauthentication failed unsafely');
  }
  await device.deleteAccount(password);
  check(alice.value == null && await exchange(beforeDeletion) == 401, 'Deletion must clear tokens');
  await verifyAccount(clients['bob']!, 'bob', 41.00);
  stdout.writeln('Account deletion: password required, session erased, other account preserved');
}
