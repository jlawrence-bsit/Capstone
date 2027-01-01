/// One notification in full (templates/shared/_notification_details.html). Opening it marks it read, on the website too.
library;

import 'package:flutter/material.dart';

import '../announcer.dart';
import '../api.dart';
import '../app_state.dart';
import '../look.dart';
import '../widgets.dart';
import 'inbox.dart';

class DetailsScreen extends StatefulWidget {
  const DetailsScreen({super.key, required this.id, required this.unread});

  final int id, unread;

  @override
  State<DetailsScreen> createState() => _DetailsScreenState();
}

class _DetailsScreenState extends State<DetailsScreen> {
  late final AppModel _app = context.getInheritedWidgetOfExactType<AppState>()!.notifier!;
  late int _unread = widget.unread;
  Map<String, dynamic>? _item;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
    Announcer.forget(widget.id);
  }

  void _failed(ApiError error) {
    if (!mounted) return;
    if (error.signedOut) {
      Navigator.of(context).popUntil((route) => route.isFirst);
      _app.signOut(because: 'Your session has ended. Please sign in again.');
    } else {
      setState(() => _error = error.message);
    }
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final data = await _app.api.details(widget.id);
      if (mounted) {
        setState(() {
          _item = data['item'] as Map<String, dynamic>;
          _unread = data['unread'] as int;
        });
      }
    } on ApiError catch (error) {
      _failed(error);
    }
  }

  /// Back to the list: looking at it again would mark it read again.
  Future<void> _markUnread() async {
    setState(() => _busy = true);
    try {
      await _app.api.mark(widget.id, read: false);
      if (mounted) Navigator.of(context).pop();
    } on ApiError catch (error) {
      _failed(error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final look = AppState.of(context).look, item = _item, urgency = item?['urgency'] as Map<String, dynamic>?, tag = item?['tag'] as Map<String, dynamic>?;
    final edge = switch (urgency?['color']) {
      'red' => const Color(0xFFDC2626),
      'orange' => const Color(0xFFEA580C),
      'amber' => const Color(0xFFF59E0B),
      _ => null,
    };
    return PageShell(
      unread: _unread,
      onBell: () => Navigator.of(context).pop(),
      child: ListView(
        padding: EdgeInsets.fromLTRB(14, 20, 14, 24 + MediaQuery.paddingOf(context).bottom),
        children: [
          Row(
            children: [
              Semantics(
                button: true,
                label: 'Back to Notifications',
                child: Material(
                  color: Colors.white,
                  shape: const CircleBorder(side: BorderSide(color: Color(0xFFD6DDE7))),
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: () => Navigator.of(context).pop(),
                    child: const SizedBox.square(dimension: 42, child: Center(child: WebIcon('chevron-left', size: 19))),
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: item == null
                    ? const SizedBox()
                    : Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(item['title'] as String, style: type(20, weight: 600, height: 25)),
                          const SizedBox(height: 6),
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            children: [
                              WebChip.quiet(item['type'] as String, icon: 'bell'),
                              const WebChip.quiet('Read', dot: true),
                              if (urgency != null) WebChip.urgency(urgency),
                              if (tag != null) WebChip.tag(tag),
                            ],
                          ),
                        ],
                      ),
              ),
            ],
          ),
          const SizedBox(height: 18),
          if (_error != null) Notice(_error!, onRetry: _load),
          if (item == null && _error == null)
            Padding(
              padding: const EdgeInsets.all(48),
              child: Center(child: CircularProgressIndicator(strokeWidth: 2.5, color: look.brand)),
            ),
          if (item != null)
            Container(
              decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(14), boxShadow: sheetShadow),
              clipBehavior: Clip.antiAlias,
              child: Container(
                decoration: edge == null
                    ? null
                    : BoxDecoration(
                        border: Border(left: BorderSide(color: edge, width: 3)),
                      ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
                      child: Wrap(
                        alignment: WrapAlignment.spaceBetween,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        spacing: 10,
                        runSpacing: 4,
                        children: [
                          Text('Message', style: type(17, weight: 600)),
                          Text(item['received'] as String, style: type(12.8, weight: 600, color: const Color(0xFF66748A))),
                        ],
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.fromLTRB(14, 20, 14, 18),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          SelectableText(item['message'] as String, style: type(14.4, height: 21.6)),
                          const SizedBox(height: 12),
                          const Divider(height: 1, thickness: 1, color: Color(0xFFEDF1F6)),
                          for (final fact in (item['facts'] as List).cast<List>()) ...[
                            const SizedBox(height: 12),
                            Text('${fact[0]}', style: type(12.5, weight: 500, color: muted, height: 17.5)),
                            const SizedBox(height: 3),
                            Text.rich(
                              TextSpan(
                                text: '${fact[1]}',
                                style: type(13.5, weight: 500, height: 18.9),
                                children: [
                                  if (fact[2] != '')
                                    TextSpan(
                                      text: '${fact[1] == '' ? '' : ' '}${fact[2]}',
                                      style: type(13.5, weight: 500, color: faint),
                                    ),
                                ],
                              ),
                            ),
                          ],
                          if (urgency != null) ...[
                            const SizedBox(height: 12),
                            Text('Urgency', style: type(12.5, weight: 500, color: muted, height: 17.5)),
                            const SizedBox(height: 4),
                            Align(alignment: Alignment.centerLeft, child: WebChip.urgency(urgency)),
                          ],
                        ],
                      ),
                    ),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                      decoration: const BoxDecoration(
                        color: Color(0xFFFAFBFD),
                        border: Border(top: BorderSide(color: Color(0xFFEDF1F6))),
                      ),
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: WebButton('Mark as Unread', busy: _busy, onPressed: _markUnread, height: 40),
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}
