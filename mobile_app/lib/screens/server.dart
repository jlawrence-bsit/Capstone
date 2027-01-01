/// The address of the system, asked once on a phone whose app was made without one (lib/store.dart builtInServer).
library;

import 'package:flutter/material.dart';

import '../api.dart';
import '../store.dart';
import 'sign_in.dart';

class ServerScreen extends StatefulWidget {
  const ServerScreen({super.key, required this.onDone, this.address});

  final String? address;
  final void Function(String server, Map<String, dynamic> look) onDone;

  @override
  State<ServerScreen> createState() => _ServerScreenState();
}

class _ServerScreenState extends State<ServerScreen> {
  late final _address = TextEditingController(text: widget.address);
  String? _error;
  bool _busy = false;

  Future<void> _connect() async {
    final server = serverAddress(_address.text);
    if (server == null) {
      setState(
        () =>
            _error = _address.text.trim().isEmpty ? 'System address is required.' : 'Enter a valid address. An address on the internet must start with https.',
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final look = (await Api(server).look())['look'] as Map<String, dynamic>;
      await Store.setServer(server);
      if (mounted) widget.onDone(server, look);
    } on ApiError catch (error) {
      if (mounted) setState(() => _error = error.status == 503 || error.status == 403 ? error.message : 'The system was not found at this address.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void dispose() {
    _address.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AuthPage(
    title: 'Connect to the system',
    subtitle: 'Enter the address you use to open the system in a browser.',
    children: [
      AuthField(
        label: 'System address',
        icon: 'monitor',
        hint: '192.168.1.10:5000',
        controller: _address,
        error: _error,
        keyboard: TextInputType.url,
        onDone: _connect,
      ),
      const SizedBox(height: 26),
      AuthButton('Connect', busy: _busy, onPressed: _connect),
    ],
  );
}
