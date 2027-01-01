/// The sign-in page of the website on a phone (templates/auth/login.html, static/auth/look.css), without Register.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api.dart';
import '../app_state.dart';
import '../look.dart';
import '../store.dart';
import '../widgets.dart';

const _field = Color(0xFF354A65);

class SignInScreen extends StatefulWidget {
  const SignInScreen({super.key});

  @override
  State<SignInScreen> createState() => _SignInScreenState();
}

class _SignInScreenState extends State<SignInScreen> {
  final _email = TextEditingController(), _password = TextEditingController();
  Map<String, String> _errors = {};
  String? _error;
  bool _busy = false;

  Future<void> _signIn() async {
    final app = AppState.of(context);
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _error = null;
      _errors = {};
    });
    try {
      final data = await Api(app.server!).signIn(_email.text.trim(), _password.text);
      TextInput.finishAutofillContext();
      await app.signedIn(data);
    } on ApiError catch (error) {
      if (mounted) {
        setState(() {
          _error = error.message.isEmpty ? null : error.message;
          _errors = error.errors;
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AppState.of(context);
    return AuthPage(
      title: 'Welcome back',
      subtitle: 'Sign in with your registered email address.',
      foot: builtInServer.isNotEmpty
          ? null
          : TextButton(
              onPressed: app.changeServer,
              child: Text.rich(
                TextSpan(
                  text: '${Uri.parse(app.server!).authority}  ',
                  style: type(12, color: muted),
                  children: [TextSpan(text: 'Change', style: type(12, weight: 600))],
                ),
              ),
            ),
      children: [
        if (app.notice != null) ...[Notice(app.notice!), const SizedBox(height: 18)],
        AutofillGroup(
          child: Column(
            children: [
              AuthField(
                label: 'Email address',
                icon: 'mail',
                hint: 'name@example.com',
                controller: _email,
                error: _errors['email'],
                keyboard: TextInputType.emailAddress,
                autofill: AutofillHints.username,
                next: true,
              ),
              const SizedBox(height: 18),
              AuthField(
                label: 'Password',
                icon: 'lock',
                hint: 'Password',
                controller: _password,
                error: _errors['password'],
                secret: true,
                autofill: AutofillHints.password,
                onDone: _signIn,
                beside: InkWell(
                  canRequestFocus: false, // "Next" of the keyboard goes from the email to the password
                  onTap: () => launchUrl(Uri.parse('${app.server}/forgot-password'), mode: LaunchMode.externalApplication),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 4),
                    child: Text('Forgot password?', style: type(12, weight: 600)),
                  ),
                ),
              ),
            ],
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 14),
          Semantics(
            liveRegion: true,
            child: Text(_error!, style: type(12.5, weight: 500, color: const Color(0xFFB42318), height: 18)),
          ),
        ],
        const SizedBox(height: 26),
        AuthButton('Sign In', busy: _busy, onPressed: _signIn),
      ],
    );
  }
}

/// The photo with the name of the system, and the sheet that rises over its lower edge.
class AuthPage extends StatelessWidget {
  const AuthPage({super.key, required this.title, required this.subtitle, required this.children, this.foot});

  final String title, subtitle;
  final List<Widget> children;
  final Widget? foot;

  @override
  Widget build(BuildContext context) {
    final app = AppState.of(context), look = app.look, screen = MediaQuery.of(context);
    final photo = (screen.size.height * .28).clamp(170.0, 260.0), names = look.systemName.split(' ');
    const usual = AssetImage('assets/images/ccsfp_building.jpg');
    return AnnotatedRegion(
      value: SystemUiOverlayStyle.light.copyWith(systemNavigationBarColor: look.desk, systemNavigationBarIconBrightness: Brightness.dark),
      child: Scaffold(
        backgroundColor: look.desk,
        body: LayoutBuilder(
          builder: (context, room) => SingleChildScrollView(
            child: ConstrainedBox(
              constraints: BoxConstraints(minHeight: room.maxHeight),
              child: IntrinsicHeight(
                child: Stack(
                  children: [
                    Positioned(
                      left: 0,
                      right: 0,
                      top: 0,
                      height: photo,
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          look.background == null || app.server == null
                              ? const Image(image: usual, fit: BoxFit.cover)
                              : Image.network(
                                  '${app.server}${look.background}',
                                  fit: BoxFit.cover,
                                  errorBuilder: (_, _, _) => const Image(image: usual, fit: BoxFit.cover),
                                ),
                          CustomPaint(
                            painter: Gradients([
                              (28, [look.cover.withValues(alpha: .88), look.brand.withValues(alpha: .45)], const [.3, 1]),
                            ]),
                          ),
                        ],
                      ),
                    ),
                    Column(
                      children: [
                        SizedBox(
                          height: photo - 28,
                          width: double.infinity,
                          child: SafeArea(
                            bottom: false,
                            child: Padding(
                              padding: const EdgeInsets.fromLTRB(20, 0, 20, 18),
                              child: FittedBox(
                                fit: BoxFit.scaleDown,
                                alignment: Alignment.bottomLeft,
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      'Integrated Property\nManagement System',
                                      style: type(24.8, weight: 700, color: Colors.white, height: 26.3, spacing: -.87),
                                    ),
                                    const SizedBox(height: 12),
                                    Text('Institutional Resources Management Portal', style: type(16, color: const Color(0xE6FFFFFF), height: 26)),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                        Container(
                          margin: const EdgeInsets.symmetric(horizontal: 16),
                          constraints: const BoxConstraints(maxWidth: 484),
                          decoration: BoxDecoration(
                            color: Colors.white,
                            borderRadius: BorderRadius.circular(16),
                            boxShadow: [
                              BoxShadow(color: look.brand.withValues(alpha: .1), spreadRadius: 1),
                              BoxShadow(color: look.cover.withValues(alpha: .34), offset: const Offset(0, 22), blurRadius: 48, spreadRadius: -18),
                            ],
                          ),
                          clipBehavior: Clip.antiAlias,
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              CustomPaint(
                                painter: Gradients([
                                  (100, [look.cover, look.brand], const [0, 1]),
                                  (152, const [Color(0x00FFFFFF), Color(0x00FFFFFF), Color(0x14FFFFFF), Color(0x14FFFFFF)], const [0, .78, .783, 1]),
                                  (118, const [Color(0x00FFFFFF), Color(0x00FFFFFF), Color(0x12FFFFFF), Color(0x12FFFFFF)], const [0, .66, .662, 1]),
                                ]),
                                child: Padding(
                                  padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
                                  child: Row(
                                    children: [
                                      Logo(look: look, server: app.server, size: 46),
                                      const SizedBox(width: 12),
                                      Expanded(
                                        child: Column(
                                          crossAxisAlignment: CrossAxisAlignment.start,
                                          children: [
                                            Text(names.first, style: type(17, weight: 700, color: Colors.white, spacing: .68)),
                                            if (names.length > 1) Text(names.skip(1).join(' '), style: type(13, color: const Color(0xDBFFFFFF))),
                                          ],
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                              ColoredBox(color: look.accent, child: const SizedBox(height: 3)),
                              Padding(
                                padding: const EdgeInsets.fromLTRB(20, 22, 20, 24),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.stretch,
                                  children: [
                                    Text(title, style: type(25.6, weight: 700, color: const Color(0xFF151A23), height: 30.7, spacing: -.51)),
                                    const SizedBox(height: 6),
                                    Text(subtitle, style: type(13.76, color: muted, height: 22.7)),
                                    const SizedBox(height: 25),
                                    ...children,
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 14),
                        ?foot,
                        const Spacer(),
                        SafeArea(
                          top: false,
                          child: Padding(
                            padding: const EdgeInsets.fromLTRB(16, 14, 16, 12),
                            child: Text(
                              '© ${DateTime.now().year} ${look.systemName}. All rights reserved.',
                              textAlign: TextAlign.center,
                              style: type(11, color: muted),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class AuthButton extends StatelessWidget {
  const AuthButton(this.label, {super.key, required this.onPressed, this.busy = false});

  final String label;
  final VoidCallback onPressed;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final look = AppState.of(context).look;
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(8),
        boxShadow: [BoxShadow(color: look.fill.withValues(alpha: .7), offset: const Offset(0, 10), blurRadius: 20, spreadRadius: -10)],
      ),
      child: WebButton(label, iconAfter: 'arrow', fill: look.fill, onFill: look.onFill, height: 48, size: 13.76, busy: busy, onPressed: onPressed),
    );
  }
}

class AuthField extends StatefulWidget {
  const AuthField({
    super.key,
    required this.label,
    required this.icon,
    required this.hint,
    required this.controller,
    this.error,
    this.keyboard,
    this.autofill,
    this.secret = false,
    this.next = false,
    this.onDone,
    this.beside,
  });

  final String label, icon, hint;
  final TextEditingController controller;
  final String? error, autofill;
  final TextInputType? keyboard;
  final bool secret, next;
  final VoidCallback? onDone;
  final Widget? beside;

  @override
  State<AuthField> createState() => _AuthFieldState();
}

class _AuthFieldState extends State<AuthField> {
  final _focus = FocusNode();
  late bool _hidden = widget.secret;

  @override
  void initState() {
    super.initState();
    _focus.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final look = AppState.of(context).look, bad = widget.error != null, on = _focus.hasFocus;
    final edge = bad
        ? const Color(0xFFD92D20)
        : on
        ? look.brand
        : const Color(0xFFCFD8E4);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(widget.label, style: type(12.5, weight: 700, color: _field)),
            ),
            ?widget.beside,
          ],
        ),
        const SizedBox(height: 6),
        Container(
          height: 48,
          decoration: BoxDecoration(
            color: on || bad ? Colors.white : mix(look.brand, .025, Colors.white),
            border: Border.all(color: edge),
            borderRadius: BorderRadius.circular(8),
            boxShadow: on ? [BoxShadow(color: mix(edge, .14, Colors.white), spreadRadius: 3)] : null,
          ),
          child: Row(
            children: [
              const SizedBox(width: 13),
              WebIcon(widget.icon, size: 16, color: on ? look.brand : faint),
              const SizedBox(width: 9),
              Expanded(
                child: Semantics(
                  label: widget.label,
                  child: TextField(
                    controller: widget.controller,
                    focusNode: _focus,
                    obscureText: _hidden,
                    autocorrect: false,
                    enableSuggestions: !widget.secret,
                    keyboardType: widget.keyboard,
                    autofillHints: widget.autofill == null ? null : [widget.autofill!],
                    textInputAction: widget.next ? TextInputAction.next : TextInputAction.done,
                    onSubmitted: widget.next ? null : (_) => widget.onDone?.call(),
                    cursorColor: look.brand,
                    style: type(14, color: const Color(0xFF1E3049)),
                    decoration: InputDecoration.collapsed(
                      hintText: widget.hint,
                      hintStyle: type(14, color: const Color(0xFF94A0B2)),
                    ),
                  ),
                ),
              ),
              if (widget.secret)
                IconButton(
                  onPressed: () => setState(() => _hidden = !_hidden),
                  tooltip: _hidden ? 'Show password' : 'Hide password',
                  icon: WebIcon('eye', size: 17, color: _hidden ? faint : look.brand),
                )
              else
                const SizedBox(width: 13),
            ],
          ),
        ),
        if (bad)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Semantics(
              liveRegion: true,
              child: Text(widget.error!, style: type(12.5, weight: 500, color: const Color(0xFFB42318))),
            ),
          ),
      ],
    );
  }
}
