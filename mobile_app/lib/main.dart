/// The mobile app of the property management system: signing in, and the user's own notifications.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'app_state.dart';
import 'screens/inbox.dart';
import 'screens/server.dart';
import 'screens/sign_in.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  final model = AppModel();
  runApp(NotificationsApp(model: model));
  model.start();
}

class NotificationsApp extends StatelessWidget {
  const NotificationsApp({super.key, required this.model});

  final AppModel model;

  @override
  Widget build(BuildContext context) => AppState(
    model: model,
    child: ListenableBuilder(
      listenable: model,
      builder: (context, _) => MaterialApp(
        title: model.look.systemName,
        debugShowCheckedModeBanner: false,
        theme: ThemeData(
          fontFamily: 'Inter',
          scaffoldBackgroundColor: Colors.white,
          colorScheme: ColorScheme.fromSeed(seedColor: model.look.brand, primary: model.look.brand, surface: Colors.white),
          textSelectionTheme: TextSelectionThemeData(cursorColor: model.look.brand, selectionHandleColor: model.look.brand),
        ),
        home: !model.ready
            ? const ColoredBox(color: Colors.white)
            : model.token != null && model.server != null
            ? InboxScreen(key: ValueKey(model.token))
            : model.server == null
            ? ServerScreen(onDone: model.connected)
            : const SignInScreen(),
      ),
    ),
  );
}
