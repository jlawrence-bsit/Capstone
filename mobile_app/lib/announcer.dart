/// The notifications of the phone itself: shown while the app is open, and by a check every 15 minutes (the shortest Android allows)
/// while it is closed.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:workmanager/workmanager.dart';

import 'api.dart';
import 'store.dart';

const _task = 'check-notifications';

@pragma('vm:entry-point')
void backgroundCheck() {
  Workmanager().executeTask((task, data) async {
    WidgetsFlutterBinding.ensureInitialized();
    try {
      await Announcer.prepare();
      await Announcer.check();
    } on ApiError {
      // No connection, or the system is closed: the next check looks again.
    }
    return true;
  });
}

class Announcer {
  static final _phone = FlutterLocalNotificationsPlugin();
  static const _channel = AndroidNotificationDetails(
    'notifications',
    'Notifications',
    channelDescription: 'Notifications of the property management system',
    importance: Importance.high,
    priority: Priority.high,
    color: Color(0xFF000034),
  );

  static Future<void> prepare({void Function(int id)? onOpen}) => _phone.initialize(
    settings: const InitializationSettings(android: AndroidInitializationSettings('ic_notification')),
    onDidReceiveNotificationResponse: (tapped) {
      final id = int.tryParse(tapped.payload ?? '');
      if (id != null) onOpen?.call(id);
    },
  );

  /// The notification whose tap opened the app, if one did.
  static Future<int?> openedBy() async {
    final start = await _phone.getNotificationAppLaunchDetails();
    return start?.didNotificationLaunchApp ?? false ? int.tryParse(start!.notificationResponse?.payload ?? '') : null;
  }

  /// Starts or stops the check of every 15 minutes. The tests give their own.
  static Future<void> Function(bool on) schedule = (on) async {
    if (!on) return Workmanager().cancelByUniqueName(_task);
    await Workmanager().initialize(backgroundCheck);
    await Workmanager().registerPeriodicTask(
      _task,
      _task,
      frequency: const Duration(minutes: 15),
      constraints: Constraints(networkType: NetworkType.connected),
      existingWorkPolicy: ExistingPeriodicWorkPolicy.keep,
    );
  };

  static Future<void> begin() async {
    await _phone.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()?.requestNotificationsPermission();
    await schedule(true);
  }

  static Future<void> end() async {
    await schedule(false);
    await _phone.cancelAll();
  }

  static Future<void> forget(int id) => _phone.cancel(id: id & 0x7fffffff);

  /// Announce what came after the newest one known. Returns whether there was something new.
  static Future<bool> check() async {
    final api = await Api.saved(), last = await Store.last;
    if (api?.token == null || last == null) return false; // signed out, or the list was never opened
    final Map<String, dynamic> found;
    try {
      found = await api!.newer(last);
    } on ApiError catch (error) {
      if (!error.signedOut) rethrow;
      await Store.signedOut();
      await schedule(false);
      await _phone.show(
        id: 0,
        title: 'Please sign in again',
        body: 'Your sign-in has ended. Sign in to keep receiving notifications.',
        notificationDetails: const NotificationDetails(android: _channel),
      );
      return true;
    }
    for (final one in (found['items'] as List).cast<Map<String, dynamic>>()) {
      final id = one['id'] as int, text = one['message'] as String;
      await _phone.show(
        id: id & 0x7fffffff,
        title: one['title'] as String,
        body: text,
        payload: '$id',
        notificationDetails: NotificationDetails(
          android: AndroidNotificationDetails(
            _channel.channelId,
            _channel.channelName,
            channelDescription: _channel.channelDescription,
            importance: _channel.importance,
            priority: _channel.priority,
            color: _channel.color,
            styleInformation: BigTextStyleInformation(text),
          ),
        ),
      );
    }
    final newest = found['last'] as int;
    if (newest > last) await Store.setLast(newest);
    return newest > last;
  }
}
