import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'api_service.dart';
import 'local_https.dart';

const _baseUrl = String.fromEnvironment(
  'API_BASE_URL',
  // Never send credentials or transaction details to an unconfigured public host.
  defaultValue: 'https://localhost:18443',
);
const _localCa = String.fromEnvironment('TRANSACTAI_LOCAL_CA');
final api = ApiService(
  const _SecureSessionStore(),
  Uri.parse(_baseUrl),
  client: _localCa.isEmpty
      ? null
      : localHttpsClient(Uri.parse(_baseUrl), _localCa),
);

class _SecureSessionStore implements SessionStore {
  const _SecureSessionStore();
  static const _storage = FlutterSecureStorage();
  static const _key = 'transactai.backend.session.$_baseUrl';

  @override
  Future<String?> read() => _storage.read(key: _key);
  @override
  Future<void> write(String? value) => value == null
      ? _storage.delete(key: _key)
      : _storage.write(key: _key, value: value);
}
