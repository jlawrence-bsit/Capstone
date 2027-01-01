# CCSFP Notifications (Android app)

Shows the notifications of the property management system on a phone. Users sign in with the same account as on the website. There is no
registration in the app.

- The list, search, All / Unread / Read, and each notification in full. Reading one in the app marks it read on the website too.
- Phone notifications: within about 30 seconds while the app is open, and by a check about every 15 minutes while it is closed (the shortest
  Android allows; battery saving can delay it). No Firebase or other outside service is used.
- The name, logo and colours are those of the website, and follow the position of the user.
- A sign-in lasts 30 days. It ends earlier after signing out, a new password, a changed account status, or when it is ended in Active Sessions.

The server side is `account/mobile_app.py`; its tests are in `tests/test_mobile_app.py`.

## Build

Flutter and the Android SDK are needed. In this folder:

```powershell
flutter build apk --release --target-platform android-arm,android-arm64
```

The file to install is `build\app\outputs\flutter-apk\app-release.apk`. Without more settings the app asks for the address of the system the
first time it is opened. For a deployed system, build the address in, and nobody is asked:

```powershell
flutter build apk --release --target-platform android-arm,android-arm64 --dart-define=SERVER_URL=https://your-address
```

Every new version must be built on the same computer, or Android refuses to install it over the old one (it is signed with that computer's debug key).

## Try it on a phone before the system is deployed

1. In `.env` of the system set `APP_HOST=0.0.0.0` and `FLASK_DEBUG=0`, then start it again with `python app.py`. Phones on the same Wi-Fi can now
   reach it. Allow Python through Windows Firewall, on private networks only.
2. Find the address of the computer with `ipconfig` (IPv4 Address, for example 192.168.1.10).
3. In the app enter `192.168.1.10:5000`.

This connection is not encrypted, so use it on your own Wi-Fi only, and take `APP_HOST` out again afterwards. The app accepts an address on the
internet only with `https`.

## Check

```powershell
flutter analyze
flutter test
```
