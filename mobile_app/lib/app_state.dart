/// Who is signed in, to which system, and how it looks.
library;

import 'package:flutter/material.dart';

import 'announcer.dart';
import 'api.dart';
import 'look.dart';
import 'store.dart';

class AppModel extends ChangeNotifier {
  String? server, token, notice;
  Look look = Look.from(null);
  Map<String, dynamic>? user;
  bool ready = false;

  /// A tapped phone notification, opened as soon as the list is there.
  final opening = ValueNotifier<int?>(null);

  Api get api => Api(server!, token);

  Future<void> start() async {
    server = await Store.server;
    token = await Store.token;
    user = await Store.read('user');
    look = Look.from(await Store.read('look'));
    await Announcer.prepare(onOpen: (id) => opening.value = id);
    opening.value = await Announcer.openedBy();
    ready = true;
    notifyListeners();
    if (token != null) {
      await Announcer.begin();
    } else if (server != null) {
      await _systemLook();
    }
  }

  void changed() => notifyListeners();

  Future<void> _systemLook() async {
    try {
      look = Look.from((await Api(server!).look())['look'] as Map<String, dynamic>);
      notifyListeners();
    } on ApiError {
      // The usual colours; signing in tells what is wrong.
    }
  }

  void connected(String address, Map<String, dynamic> shown) {
    server = address;
    look = Look.from(shown);
    notifyListeners();
  }

  void changeServer() {
    server = null;
    notice = null;
    notifyListeners();
  }

  Future<void> signedIn(Map<String, dynamic> data) async {
    await Store.signedIn(data['token'] as String);
    token = data['token'] as String;
    notice = null;
    await seen(data);
    notifyListeners();
    await Announcer.begin();
  }

  /// The name, position and colours can change on the website.
  Future<void> seen(Map<String, dynamic> data) async {
    final before = '$user ${look.primary} ${look.accent} ${look.systemName} ${look.logo}';
    user = data['user'] as Map<String, dynamic>;
    look = Look.from(data['look'] as Map<String, dynamic>);
    if (before != '$user ${look.primary} ${look.accent} ${look.systemName} ${look.logo}') {
      await Store.write('user', user);
      await Store.write('look', data['look']);
      notifyListeners();
    }
  }

  Future<void> signOut({String? because}) async {
    if (because == null) {
      try {
        await api.signOut();
      } on ApiError {
        // Without a connection the phone still forgets the sign-in; the system ends it after 30 days.
      }
    }
    await Store.signedOut();
    await Announcer.end();
    token = null;
    user = null;
    notice = because;
    opening.value = null;
    notifyListeners();
    await _systemLook();
  }
}

class AppState extends InheritedNotifier<AppModel> {
  const AppState({super.key, required AppModel model, required super.child}) : super(notifier: model);

  static AppModel of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<AppState>()!.notifier!;
}
