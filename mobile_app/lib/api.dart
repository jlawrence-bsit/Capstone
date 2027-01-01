/// The system's own answers (account/mobile_app.py), and what to say when there is none.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'store.dart';

class ApiError implements Exception {
  ApiError(this.message, {this.status = 0, this.errors = const {}});

  final String message;
  final int status;
  final Map<String, String> errors;

  bool get signedOut => status == 401;
}

/// "192.168.1.5:5000" as an address. Null when it is not one, or when a password would travel unprotected over the internet:
/// without https only a computer on the same network is accepted.
String? serverAddress(String typed) {
  var text = typed.trim().replaceAll(RegExp(r'/+$'), '');
  if (text.isEmpty || text.contains(RegExp(r'\s'))) return null;
  final given = text.contains('://');
  if (!given) text = 'https://$text';
  var uri = Uri.tryParse(text);
  if (uri == null || uri.host.isEmpty || uri.userInfo.isNotEmpty || !{'http', 'https'}.contains(uri.scheme)) return null;
  final near = RegExp(
    r'^(localhost|127\.\d+\.\d+\.\d+|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|[\w-]+\.local)$',
  ).hasMatch(uri.host);
  if (!given && near) uri = uri.replace(scheme: 'http', port: uri.hasPort ? uri.port : 5000);
  if (uri.scheme == 'http' && !near) return null;
  return Uri(scheme: uri.scheme, host: uri.host, port: uri.hasPort ? uri.port : null).toString();
}

class Api {
  Api(this.server, [this.token]);

  final String server;
  final String? token;

  /// The client of every request; the tests give their own.
  static http.Client client = http.Client();

  static Future<Api?> saved() async {
    final server = await Store.server;
    return server == null ? null : Api(server, await Store.token);
  }

  Future<Map<String, dynamic>> _ask(String method, String path, [Object? body]) async {
    final request = http.Request(method, Uri.parse('$server/api/app$path'))..headers['Accept'] = 'application/json';
    if (token != null) request.headers['Authorization'] = 'Bearer $token';
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }
    final http.Response answer;
    try {
      answer = await http.Response.fromStream(await client.send(request).timeout(const Duration(seconds: 20))).timeout(const Duration(seconds: 20));
    } on Exception catch (error) {
      if (error is SocketException || error is TimeoutException || error is http.ClientException || error is HandshakeException) {
        throw ApiError('The system cannot be reached. Please check your connection and try again.');
      }
      rethrow;
    }
    Object? data;
    try {
      data = jsonDecode(utf8.decode(answer.bodyBytes));
    } on FormatException {
      data = null;
    }
    if (answer.statusCode == 200 && data is Map<String, dynamic>) return data;
    final said = data is Map<String, dynamic> ? data : const <String, dynamic>{};
    throw ApiError(
      said['error'] as String? ?? 'The service is temporarily unavailable. Please try again later.',
      status: answer.statusCode,
      errors: {for (final one in (said['errors'] as Map? ?? {}).entries) '${one.key}': '${one.value}'},
    );
  }

  Future<Map<String, dynamic>> look() => _ask('GET', '/look');
  Future<Map<String, dynamic>> signIn(String email, String password) => _ask('POST', '/sign-in', {'email': email, 'password': password});
  Future<void> signOut() => _ask('POST', '/sign-out');
  Future<Map<String, dynamic>> notifications({String state = '', String q = '', int page = 1}) =>
      _ask('GET', '/notifications?${Uri(queryParameters: {'state': state, 'q': q, 'page': '$page'}).query}');
  Future<Map<String, dynamic>> newer(int after) => _ask('GET', '/notifications/new?after=$after');
  Future<Map<String, dynamic>> details(int id) => _ask('GET', '/notifications/$id');
  Future<Map<String, dynamic>> mark(int id, {required bool read}) => _ask('POST', '/notifications/$id/read', {'read': read});
  Future<Map<String, dynamic>> readAll() => _ask('POST', '/notifications/read-all');
}
