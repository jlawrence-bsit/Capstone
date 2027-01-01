/// What the app keeps on the phone, encrypted: the address of the system, the sign-in, and the newest notification it has announced.
library;

import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// The address of the deployed system, built into the app: flutter build apk --dart-define=SERVER_URL=https://...
/// Without it the app asks for the address the first time it is opened.
const builtInServer = String.fromEnvironment('SERVER_URL');

class Store {
  static const _box = FlutterSecureStorage();

  static Future<String?> get server async => builtInServer.isNotEmpty ? builtInServer : await _box.read(key: 'server');
  static Future<void> setServer(String value) => _box.write(key: 'server', value: value);

  static Future<String?> get token => _box.read(key: 'token');

  static Future<void> signedIn(String token) async {
    await _box.write(key: 'last', value: null);
    await _box.write(key: 'token', value: token);
  }

  static Future<void> signedOut() async {
    for (final key in ['token', 'last', 'user', 'look']) {
      await _box.delete(key: key);
    }
  }

  static Future<int?> get last async => int.tryParse(await _box.read(key: 'last') ?? '');
  static Future<void> setLast(int value) => _box.write(key: 'last', value: '$value');

  static Future<Map<String, dynamic>?> read(String key) async {
    try {
      return jsonDecode(await _box.read(key: key) ?? 'null') as Map<String, dynamic>?;
    } on FormatException {
      return null;
    }
  }

  static Future<void> write(String key, Object? value) => _box.write(key: key, value: jsonEncode(value));
}
