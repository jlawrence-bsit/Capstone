/// The Notifications page of the website on a phone (templates/shared/notifications.html).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../announcer.dart';
import '../api.dart';
import '../app_state.dart';
import '../look.dart';
import '../store.dart';
import '../widgets.dart';
import 'details.dart';

class InboxScreen extends StatefulWidget {
  const InboxScreen({super.key});

  @override
  State<InboxScreen> createState() => _InboxScreenState();
}

class _InboxScreenState extends State<InboxScreen> with WidgetsBindingObserver {
  static const _every = Duration(seconds: 30);

  final _search = TextEditingController(), _scroll = ScrollController();
  late final AppModel _app = context.getInheritedWidgetOfExactType<AppState>()!.notifier!;
  Timer? _timer, _typing;
  List<Map<String, dynamic>>? _items;
  Map<String, dynamic> _counts = const {'all': 0, 'unread': 0, 'read': 0};
  String _state = '';
  String? _error;
  int _unread = 0, _page = 1, _asked = 0;
  bool _more = false, _adding = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scroll.addListener(() {
      if (_scroll.position.extentAfter < 500) _addPage();
    });
    _app.opening.addListener(_openTapped);
    _load();
    _timer = Timer.periodic(_every, (_) => _lookForNew());
    WidgetsBinding.instance.addPostFrameCallback((_) => _openTapped());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _app.opening.removeListener(_openTapped);
    _timer?.cancel();
    _typing?.cancel();
    _search.dispose();
    _scroll.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _timer ??= Timer.periodic(_every, (_) => _lookForNew());
      _load();
    } else if (state == AppLifecycleState.paused) {
      _timer?.cancel(); // closed or behind another app: the check of every 15 minutes takes over
      _timer = null;
    }
  }

  void _openTapped() {
    final id = _app.opening.value;
    if (id == null || !mounted) return;
    _app.opening.value = null;
    Navigator.of(context).popUntil((route) => route.isFirst);
    _open(id);
  }

  Future<void> _lookForNew() async {
    try {
      final news = await Announcer.check();
      if (!mounted) return;
      if (await Store.token == null) return _ended();
      if (news || _error != null) await _load();
    } on ApiError {
      // The list tells when it cannot be refreshed.
    }
  }

  void _ended() => _app.signOut(because: 'Your session has ended. Please sign in again.');

  Future<void> _load() async {
    final asked = ++_asked;
    try {
      final data = await _app.api.notifications(state: _state, q: _search.text.trim());
      if (!mounted || asked != _asked) return;
      final known = await Store.last ?? -1, last = data['last'] as int;
      if (last > known) await Store.setLast(last);
      if (!mounted) return;
      setState(() {
        _items = (data['items'] as List).cast();
        _counts = data['counts'] as Map<String, dynamic>;
        _unread = data['unread'] as int;
        _more = data['more'] as bool;
        _page = 1;
        _error = null;
      });
      await _app.seen(data);
    } on ApiError catch (error) {
      if (!mounted || asked != _asked) return;
      if (error.signedOut) return _ended();
      setState(() => _error = error.message);
    }
  }

  Future<void> _addPage() async {
    if (!_more || _adding || _items == null) return;
    setState(() => _adding = true);
    final asked = _asked;
    try {
      final data = await _app.api.notifications(state: _state, q: _search.text.trim(), page: _page + 1);
      if (!mounted || asked != _asked) return;
      final here = {for (final one in _items!) one['id']};
      setState(() {
        _items = [..._items!, ...(data['items'] as List).cast<Map<String, dynamic>>().where((one) => !here.contains(one['id']))];
        _more = data['more'] as bool;
        _page = _page + 1;
      });
    } on ApiError catch (error) {
      if (mounted && asked == _asked) {
        setState(() {
          _error = error.message;
          _more = false;
        });
      }
    } finally {
      if (mounted) setState(() => _adding = false);
    }
  }

  Future<void> _do(Future<Object?> Function() action) async {
    try {
      await action();
      await _load();
    } on ApiError catch (error) {
      if (!mounted) return;
      if (error.signedOut) return _ended();
      setState(() => _error = error.message);
    }
  }

  void _show(String state) {
    if (state == _state) return;
    setState(() {
      _state = state;
      _items = null;
    });
    _load();
  }

  Future<void> _open(int id) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => DetailsScreen(id: id, unread: _unread),
      ),
    );
    if (mounted && _app.token != null) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final app = AppState.of(context), look = app.look, items = _items;
    return PageShell(
      unread: _unread,
      onBell: () => _show('unread'),
      child: RefreshIndicator(
        color: look.brand,
        backgroundColor: Colors.white,
        onRefresh: _load,
        child: CustomScrollView(
          controller: _scroll,
          physics: const AlwaysScrollableScrollPhysics(),
          slivers: [
            if (_error != null)
              SliverPadding(
                padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
                sliver: SliverToBoxAdapter(child: Notice(_error!, onRetry: _load)),
              ),
            SliverPadding(
              padding: EdgeInsets.fromLTRB(14, 17, 14, 20 + MediaQuery.paddingOf(context).bottom),
              sliver: DecoratedSliver(
                decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(14), boxShadow: sheetShadow),
                sliver: SliverMainAxisGroup(
                  slivers: [
                    SliverToBoxAdapter(child: _head(look)),
                    if (items == null)
                      SliverToBoxAdapter(
                        child: _error == null
                            ? Padding(
                                padding: const EdgeInsets.all(48),
                                child: Center(child: CircularProgressIndicator(strokeWidth: 2.5, color: look.brand)),
                              )
                            : const SizedBox(height: 24),
                      )
                    else if (items.isEmpty)
                      SliverToBoxAdapter(child: _empty(look))
                    else
                      SliverPadding(
                        padding: const EdgeInsets.fromLTRB(15, 0, 15, 14),
                        sliver: SliverList.separated(
                          itemCount: items.length + (_adding ? 1 : 0),
                          separatorBuilder: (_, _) => const Divider(height: 1, thickness: 1, color: Color(0xFFEDF1F6)),
                          itemBuilder: (_, i) => i == items.length
                              ? Padding(
                                  padding: const EdgeInsets.all(18),
                                  child: Center(
                                    child: SizedBox.square(dimension: 20, child: CircularProgressIndicator(strokeWidth: 2, color: look.brand)),
                                  ),
                                )
                              : NotificationRow(
                                  items[i],
                                  key: ValueKey(items[i]['id']),
                                  accent: look.accent,
                                  onOpen: () => _open(items[i]['id'] as int),
                                  onMark: () => _do(() => _app.api.mark(items[i]['id'] as int, read: !(items[i]['read'] as bool))),
                                ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _head(Look look) => Padding(
    padding: const EdgeInsets.fromLTRB(15, 12, 15, 0),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 2),
          child: SizedBox(
            width: double.infinity,
            child: Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 12,
              runSpacing: 10,
              children: [
                Text('Inbox', style: type(17, weight: 600)),
                WebButton('Mark All as Read', icon: 'check', onPressed: _unread > 0 ? () => _do(_app.api.readAll) : null),
              ],
            ),
          ),
        ),
        const SizedBox(height: 14),
        Container(
          height: 42,
          decoration: BoxDecoration(
            color: Colors.white,
            border: Border.all(color: line),
            borderRadius: BorderRadius.circular(8),
          ),
          child: Row(
            children: [
              const SizedBox(width: 12),
              const WebIcon('search', size: 16, color: faint),
              const SizedBox(width: 9),
              Expanded(
                child: TextField(
                  controller: _search,
                  textInputAction: TextInputAction.search,
                  cursorColor: look.brand,
                  style: type(13.5),
                  decoration: InputDecoration.collapsed(
                    hintText: 'Search',
                    hintStyle: type(13.5, color: faint),
                  ),
                  onChanged: (_) {
                    _typing?.cancel();
                    _typing = Timer(const Duration(milliseconds: 400), _load);
                    setState(() {});
                  },
                ),
              ),
              if (_search.text.isNotEmpty)
                IconButton(
                  tooltip: 'Clear',
                  icon: const WebIcon('close', size: 15, color: faint),
                  onPressed: () {
                    _typing?.cancel();
                    _search.clear();
                    _load();
                  },
                ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              for (final (state, label, key) in const [('', 'All', 'all'), ('unread', 'Unread', 'unread'), ('read', 'Read', 'read')])
                _tab(look, state, label, '${_counts[key]}'),
            ],
          ),
        ),
        const SizedBox(height: 10),
        const Divider(height: 1, thickness: 1, color: Color(0xFFEDF1F6)),
      ],
    ),
  );

  Widget _tab(Look look, String state, String label, String count) {
    final on = state == _state;
    return Semantics(
      button: true,
      selected: on,
      child: Padding(
        padding: const EdgeInsets.only(right: 4),
        child: Material(
          color: on ? look.tint : Colors.transparent,
          borderRadius: BorderRadius.circular(8),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: () => _show(state),
            child: Container(
              height: 38,
              padding: const EdgeInsets.symmetric(horizontal: 13),
              child: Row(
                children: [
                  Text(label, style: type(13, weight: 600)),
                  const SizedBox(width: 7),
                  Container(
                    constraints: const BoxConstraints(minWidth: 20),
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                    decoration: BoxDecoration(color: on ? Colors.white : const Color(0xFFEFF2F6), borderRadius: BorderRadius.circular(999)),
                    child: Text(count, textAlign: TextAlign.center, style: type(11.5, weight: 700, height: 17.25)),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _empty(Look look) {
    final searched = _search.text.trim().isNotEmpty;
    final (icon, text) = searched
        ? ('search', 'No matching notifications')
        : switch (_state) {
            'unread' => ('check', 'You are all caught up'),
            'read' => ('bell', 'No read notifications'),
            _ => ('bell', 'No notifications yet'),
          };
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 44, 20, 52),
      child: Column(
        children: [
          Container(
            width: 56,
            height: 56,
            alignment: Alignment.center,
            decoration: BoxDecoration(color: look.tint, shape: BoxShape.circle),
            child: WebIcon(icon, size: 26, color: look.brand),
          ),
          const SizedBox(height: 14),
          Text(text, textAlign: TextAlign.center, style: type(15, weight: 600)),
        ],
      ),
    );
  }
}

/// One notification in the list: the whole row opens it.
class NotificationRow extends StatelessWidget {
  const NotificationRow(this.item, {super.key, required this.accent, required this.onOpen, required this.onMark});

  final Map<String, dynamic> item;
  final Color accent;
  final VoidCallback onOpen, onMark;

  @override
  Widget build(BuildContext context) {
    final read = item['read'] as bool, urgency = item['urgency'] as Map<String, dynamic>?, tag = item['tag'] as Map<String, dynamic>?;
    final (ground, edge) = switch (urgency?['color']) {
      'red' => (const Color(0xFFFDEEEE), const Color(0xFFDC2626)),
      'orange' => (const Color(0xFFFFF7ED), const Color(0xFFEA580C)),
      'amber' => (const Color(0xFFFFFBEB), const Color(0xFFF59E0B)),
      _ => (read ? Colors.white : const Color(0xFFF6F9FE), null),
    };
    return Material(
      color: ground,
      child: InkWell(
        onTap: onOpen,
        child: Container(
          decoration: edge == null
              ? null
              : BoxDecoration(
                  border: Border(left: BorderSide(color: edge, width: 4)),
                ),
          padding: EdgeInsets.fromLTRB(edge == null ? 8 : 4, 14, 6, 14),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                width: 9,
                height: 9,
                margin: const EdgeInsets.only(top: 5, right: 10),
                decoration: BoxDecoration(color: read ? Colors.transparent : accent, shape: BoxShape.circle),
              ),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text.rich(
                      TextSpan(
                        text: item['title'] as String,
                        style: type(13.5, weight: 700, height: 19),
                        children: [
                          for (final mark in [
                            if (!read) const WebChip.info('New'),
                            if (urgency != null) WebChip.urgency(urgency),
                            if (tag != null) WebChip.tag(tag),
                          ]) ...[
                            const TextSpan(text: '  '), // spaces, so a chip on the next line starts at the edge
                            WidgetSpan(alignment: PlaceholderAlignment.middle, child: mark),
                          ],
                        ],
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(item['message'] as String, maxLines: 2, overflow: TextOverflow.ellipsis, style: type(13.5, height: 20.25)),
                    const SizedBox(height: 6),
                    Text(item['when'] as String, style: type(12, color: muted)),
                    const SizedBox(height: 10),
                    WebButton(read ? 'Mark Unread' : 'Mark Read', height: 36, size: 12.5, onPressed: onMark),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The top of every page: the logo, Notifications, the bell with what is unread, and the profile.
class PageShell extends StatelessWidget {
  const PageShell({super.key, required this.child, required this.unread, this.onBell});

  final Widget child;
  final int unread;
  final VoidCallback? onBell;

  @override
  Widget build(BuildContext context) {
    final app = AppState.of(context), look = app.look, fill = look.fill;
    return AnnotatedRegion(
      value: SystemUiOverlayStyle.dark.copyWith(statusBarColor: Colors.transparent, systemNavigationBarColor: Colors.white),
      child: Scaffold(
        body: SafeArea(
          bottom: false,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
                child: Row(
                  children: [
                    Logo(look: look, server: app.server, size: 40),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text('Notifications', maxLines: 1, overflow: TextOverflow.ellipsis, style: type(18, weight: 600)),
                    ),
                    Semantics(
                      button: onBell != null,
                      label: '$unread unread',
                      child: InkResponse(
                        onTap: onBell,
                        radius: 24,
                        child: SizedBox(
                          width: 46,
                          height: 42,
                          child: Stack(
                            alignment: Alignment.centerLeft,
                            children: [
                              Container(
                                width: 38,
                                height: 38,
                                alignment: Alignment.center,
                                decoration: const BoxDecoration(color: Colors.white, shape: BoxShape.circle, boxShadow: sheetShadow),
                                child: WebIcon('bell', size: 20, color: look.brand),
                              ),
                              if (unread > 0)
                                Positioned(
                                  right: 0,
                                  top: 0,
                                  child: Container(
                                    constraints: const BoxConstraints(minWidth: 17),
                                    padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                                    decoration: BoxDecoration(color: const Color(0xFFB91C1C), borderRadius: BorderRadius.circular(999)),
                                    child: ExcludeSemantics(
                                      child: Text(
                                        unread > 99 ? '99+' : '$unread',
                                        textAlign: TextAlign.center,
                                        style: type(10.5, weight: 700, color: Colors.white, height: 15),
                                      ),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Semantics(
                      button: true,
                      label: 'Account',
                      child: InkResponse(
                        onTap: () => showAccount(context),
                        radius: 24,
                        child: Container(
                          width: 38,
                          height: 38,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(color: fill, shape: BoxShape.circle),
                          child: ExcludeSemantics(
                            child: Text('${app.user?['initial'] ?? ''}', style: type(14, weight: 700, color: look.onFill)),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              Container(
                height: 1,
                margin: const EdgeInsets.symmetric(horizontal: 14),
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    colors: [fill.withValues(alpha: 0), fill.withValues(alpha: .5), fill.withValues(alpha: .5), fill.withValues(alpha: 0)],
                    stops: const [0, .22, .78, 1],
                  ),
                ),
              ),
              Expanded(child: child),
            ],
          ),
        ),
      ),
    );
  }
}

/// Who is signed in, and Log Out.
Future<void> showAccount(BuildContext context) async {
  final app = context.getInheritedWidgetOfExactType<AppState>()!.notifier!, look = app.look, user = app.user ?? const {};
  final out = await showModalBottomSheet<bool>(
    context: context,
    backgroundColor: Colors.white,
    shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
    builder: (context) => SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 18),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                CircleAvatar(
                  radius: 23,
                  backgroundColor: look.fill,
                  child: Text('${user['initial'] ?? ''}', style: type(17, weight: 700, color: look.onFill)),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('${user['name'] ?? ''}', style: type(15, weight: 600)),
                      const SizedBox(height: 2),
                      Text('${user['position'] ?? ''}', style: type(13, color: muted)),
                      const SizedBox(height: 2),
                      Text('${user['email'] ?? ''}', style: type(13, color: muted)),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 22),
            WebButton('Log Out', icon: 'logout', color: danger, edge: const Color(0xFFF1C9D0), height: 44, onPressed: () => Navigator.pop(context, true)),
          ],
        ),
      ),
    ),
  );
  if (out != true || !context.mounted) return;
  Navigator.of(context).popUntil((route) => route.isFirst);
  await app.signOut();
}
