import 'dart:convert';

import 'package:ccsfp_notifications/announcer.dart';
import 'package:ccsfp_notifications/api.dart';
import 'package:ccsfp_notifications/app_state.dart';
import 'package:ccsfp_notifications/look.dart';
import 'package:ccsfp_notifications/main.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const look = {'system_name': 'CCSFP Property Management', 'primary': '#0F766E', 'accent': '#8B0000', 'logo': null, 'background': null};
const person = {'id': 2, 'name': 'Lab Custodian', 'initial': 'L', 'email': 'lab@example.com', 'position': 'Laboratory Custodian'};

/// The system, as the app sees it.
class System {
  bool signedIn = true, closed = false;
  final rows = [
    {
      'id': 8,
      'title': 'Maintenance due soon',
      'message': '120 items',
      'read': false,
      'when': 'Jan 02, 2027 01:43 AM',
      'urgency': {'color': 'amber', 'label': 'Due Soon'},
      'tag': null,
    },
    {
      'id': 7,
      'title': 'PCs assigned',
      'message': '20 new PCs',
      'read': true,
      'when': 'Jan 01, 2027 01:43 AM',
      'urgency': null,
      'tag': {'kind': 'resolved', 'label': 'Completed'},
    },
  ];

  Future<http.Response> answer(http.Request request) async {
    http.Response say(Object data, [int status = 200]) => http.Response.bytes(utf8.encode(jsonEncode(data)), status);
    final path = request.url.path.replaceFirst('/api/app', '');
    if (closed) return say({'error': 'Back at 5 PM.'}, 503);
    if (path == '/look') return say({'look': look});
    if (path == '/sign-in') {
      final given = jsonDecode(request.body) as Map;
      if (given['password'] != 'right') {
        return say({
          'error': '',
          'errors': {'password': 'Invalid password.'},
        }, 400);
      }
      return say({'token': 'T', 'user': person, 'look': look});
    }
    if (!signedIn || request.headers['Authorization'] != 'Bearer T') return say({'error': 'Please sign in again.'}, 401);
    final unread = rows.where((one) => one['read'] == false).length;
    if (path == '/notifications') {
      final state = request.url.queryParameters['state'];
      return say({
        'items': [
          for (final one in rows)
            if (state == '' || (state == 'read') == one['read']) one,
        ],
        'more': false,
        'last': 8,
        'unread': unread,
        'user': person,
        'look': look,
        'counts': {'all': rows.length, 'unread': unread, 'read': rows.length - unread},
      });
    }
    if (path == '/notifications/read-all') {
      for (final one in rows) {
        one['read'] = true;
      }
      return say({'ok': true, 'unread': 0});
    }
    if (path == '/notifications/new') return say({'unread': unread, 'last': 8, 'items': <Object>[]});
    final parts = path.split('/'), row = rows.firstWhere((one) => '${one['id']}' == parts[2]);
    if (path.endsWith('/read')) row['read'] = (jsonDecode(request.body) as Map)['read'] as bool;
    if (parts.length == 3) row['read'] = true;
    return say({
      'ok': true,
      'unread': rows.where((one) => one['read'] == false).length,
      'item': {
        ...row,
        'type': 'Maintenance reminder',
        'received': 'January 02, 2027 · 01:43 AM',
        'facts': [
          ['Type', 'Maintenance reminder', ''],
          ['Urgency', '', 'Not urgent'],
        ],
      },
    });
  }
}

void main() {
  late System system;

  Future<AppModel> open(WidgetTester tester, Map<String, String> saved) async {
    tester.view.physicalSize = const Size(1080, 2340);
    tester.view.devicePixelRatio = 2.75;
    addTearDown(tester.view.reset);
    system = System();
    Api.client = MockClient(system.answer);
    FlutterSecureStorage.setMockInitialValues(saved);
    AndroidFlutterLocalNotificationsPlugin.registerWith();
    const phone = MethodChannel('dexterous.com/flutter/local_notifications');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(phone, (call) async => null);
    Announcer.schedule = (on) async {};
    final model = AppModel();
    await tester.pumpWidget(NotificationsApp(model: model));
    model.server = saved['server'];
    model.token = saved['token'];
    model.user = person;
    model.look = Look.from(look);
    model.ready = true;
    model.changed();
    await tester.pumpAndSettle();
    return model;
  }

  const here = {'server': 'http://192.168.1.5:5000'};

  Future<void> close(WidgetTester tester) => tester.pumpWidget(const SizedBox());

  test('a password never travels unprotected over the internet', () {
    expect(serverAddress('192.168.1.5:5000'), 'http://192.168.1.5:5000');
    expect(serverAddress('192.168.1.5'), 'http://192.168.1.5:5000');
    expect(serverAddress('ccsfp.example.com/'), 'https://ccsfp.example.com');
    expect(serverAddress('http://ccsfp.example.com'), null);
    expect(serverAddress('http://172.32.0.1'), null);
    expect(serverAddress('ftp://192.168.1.5'), null);
    expect(serverAddress('not an address'), null);
    expect(serverAddress(''), null);
  });

  test('the colours are those of the website', () {
    final green = Look.from(look);
    expect([green.brand.r, green.brand.g, green.brand.b].map((v) => (v * 255).round()), [15, 118, 110].map((v) => closeTo(v, 12)));
    expect(green.onFill, Colors.white);
    expect(Look.from({'primary': '#FDE047'}).onFill, Colors.black);
    expect(Look.from({'primary': 'nonsense'}).primary, const Color(0xFF000034));
  });

  testWidgets('signing in tells what is wrong, and has no Register', (tester) async {
    await open(tester, here);
    expect(find.text('Welcome back'), findsOneWidget);
    expect(find.textContaining('Register'), findsNothing);
    await tester.enterText(find.byType(TextField).first, 'lab@example.com');
    await tester.testTextInput.receiveAction(TextInputAction.next);
    await tester.pump();
    expect(tester.widget<TextField>(find.byType(TextField).last).focusNode!.hasFocus, isTrue);
    await tester.enterText(find.byType(TextField).last, 'wrong');
    await tester.tap(find.text('Sign In'));
    await tester.pumpAndSettle();
    expect(find.text('Invalid password.'), findsOneWidget);
    system.closed = true;
    await tester.tap(find.text('Sign In'));
    await tester.pumpAndSettle();
    expect(find.text('Back at 5 PM.'), findsOneWidget);
    await close(tester);
  });

  testWidgets('the list, its tabs, and one notification', (tester) async {
    await open(tester, {...here, 'token': 'T'});
    expect(find.textContaining('Maintenance due soon'), findsOneWidget);
    expect(find.text('Due Soon'), findsOneWidget);
    expect(find.text('New'), findsOneWidget);
    await tester.tap(find.text('Read'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Maintenance due soon'), findsNothing);
    await tester.tap(find.text('All'));
    await tester.pumpAndSettle();
    await tester.tap(find.textContaining('Maintenance due soon'));
    await tester.pumpAndSettle();
    expect(find.text('Message'), findsOneWidget);
    expect(system.rows.first['read'], true);
    await tester.tap(find.text('Mark as Unread'));
    await tester.pumpAndSettle();
    expect(system.rows.first['read'], false);
    await tester.tap(find.text('Mark All as Read'));
    await tester.pumpAndSettle();
    expect(find.text('New'), findsNothing);
    await close(tester);
  });

  testWidgets('a session ended on the website goes back to signing in', (tester) async {
    final model = await open(tester, {...here, 'token': 'T'});
    system.signedIn = false;
    await tester.tap(find.text('Unread'));
    await tester.pumpAndSettle();
    expect(model.token, null);
    expect(find.text('Your session has ended. Please sign in again.'), findsOneWidget);
    await close(tester);
  });

  testWidgets('large letters still fit', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 1.6;
    addTearDown(tester.platformDispatcher.clearAllTestValues);
    await open(tester, {...here, 'token': 'T'});
    expect(tester.takeException(), null);
    await close(tester);
    await open(tester, here);
    expect(tester.takeException(), null);
    await close(tester);
  });
}
