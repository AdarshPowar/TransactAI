import 'dart:convert';
import 'dart:io';

import 'package:http/io_client.dart';

/// Trust the private development CA only for an explicitly selected loopback
/// build. No operating-system trust settings or TLS checks are changed.
IOClient localHttpsClient(Uri origin, String encodedPem) {
  if (origin.scheme != 'https' ||
      origin.host != 'localhost' ||
      origin.userInfo.isNotEmpty ||
      origin.hasQuery ||
      origin.hasFragment ||
      origin.path.isNotEmpty) {
    throw ArgumentError('A local CA requires a localhost HTTPS origin');
  }
  final context = SecurityContext(withTrustedRoots: false)
    ..setTrustedCertificatesBytes(base64Decode(encodedPem));
  final client = HttpClient(context: context)..findProxy = (_) => 'DIRECT';
  return IOClient(client);
}
