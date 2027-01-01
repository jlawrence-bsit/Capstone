/// The parts of the website's pages: icons (templates/shared/macros.html), buttons, chips, the logo.
library;

import 'package:flutter/material.dart';
import 'package:flutter_svg/flutter_svg.dart';

import 'look.dart';

const _paths = {
  'mail': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  'lock': '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  'eye': '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  'arrow': '<path d="M5 12h14M13 6l6 6-6 6"/>',
  'chevron-left': '<path d="m15 6-6 6 6 6"/>',
  'check': '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  'search': '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  'close': '<path d="m6 6 12 12M18 6 6 18"/>',
  'logout': '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  'bell': '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/>',
  'alert': '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01"/>',
  'monitor': '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
};

class WebIcon extends StatelessWidget {
  const WebIcon(this.name, {super.key, this.size = 18, this.color = ink});

  final String name;
  final double size;
  final Color color;

  @override
  Widget build(BuildContext context) => SvgPicture.string(
    '<svg viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${_paths[name]}</svg>',
    width: size,
    height: size,
    colorFilter: ColorFilter.mode(color, BlendMode.srcIn),
  );
}

/// The logo on its own, nothing behind it: the one uploaded in Appearance & Branding, or the usual one.
class Logo extends StatelessWidget {
  const Logo({super.key, required this.look, required this.server, required this.size});

  final Look look;
  final String? server;
  final double size;

  @override
  Widget build(BuildContext context) {
    final usual = Image.asset('assets/images/ccsfp_logo.png', width: size, height: size);
    return look.logo == null || server == null ? usual : Image.network('$server${look.logo}', width: size, height: size, errorBuilder: (_, _, _) => usual);
  }
}

/// A button of the website: plain white, filled with the colour of the position, or red words on white.
class WebButton extends StatelessWidget {
  const WebButton(
    this.label, {
    super.key,
    this.onPressed,
    this.icon,
    this.iconAfter,
    this.fill,
    this.onFill,
    this.color = ink,
    this.edge = line,
    this.height = 38,
    this.size = 13,
    this.busy = false,
  });

  final String label;
  final VoidCallback? onPressed;
  final String? icon, iconAfter;
  final Color? fill, onFill;
  final Color color, edge;
  final double height, size;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final words = fill == null ? color : onFill ?? Colors.white, off = onPressed == null && !busy;
    return Opacity(
      opacity: off ? .45 : 1,
      child: Material(
        color: fill ?? Colors.white,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(8),
          side: fill == null ? BorderSide(color: edge) : BorderSide.none,
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: busy ? null : onPressed,
          child: Container(
            constraints: BoxConstraints(minHeight: height),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: busy
                  ? [SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2, color: words))]
                  : [
                      if (icon != null) ...[WebIcon(icon!, size: 15, color: words), const SizedBox(width: 7)],
                      Flexible(
                        child: Text(
                          label,
                          textAlign: TextAlign.center,
                          style: type(size, weight: 600, color: words),
                        ),
                      ),
                      if (iconAfter != null) ...[const SizedBox(width: 9), WebIcon(iconAfter!, size: 14, color: words)],
                    ],
            ),
          ),
        ),
      ),
    );
  }
}

/// The light chips: New, Due Soon, Overdue, Completed, ...
class WebChip extends StatelessWidget {
  const WebChip(this.label, this.color, this.words, {super.key, this.dot = false, this.icon});

  const WebChip.info(String label, {Key? key}) : this(label, const Color(0xFF3B8EF5), const Color(0xFF1D5FB4), key: key);
  const WebChip.quiet(String label, {Key? key, bool dot = false, String? icon})
    : this(label, const Color(0xFF7C96BC), const Color(0xFF475569), key: key, dot: dot, icon: icon);

  factory WebChip.urgency(Map<String, dynamic> mark) => mark['color'] == 'red'
      ? WebChip(mark['label'] as String, const Color(0xFFEF4444), const Color(0xFFB42318), dot: true)
      : WebChip(mark['label'] as String, const Color(0xFFF07F2D), const Color(0xFF9A4508), dot: true);

  factory WebChip.tag(Map<String, dynamic> tag) => switch (tag['kind']) {
    'resolved' => WebChip(tag['label'] as String, const Color(0xFF22A35A), const Color(0xFF15703A)),
    'open' => WebChip.info(tag['label'] as String),
    _ => WebChip.quiet(tag['label'] as String),
  };

  final String label;
  final Color color, words;
  final bool dot;
  final String? icon;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 1),
    decoration: BoxDecoration(color: color.withValues(alpha: .16), borderRadius: BorderRadius.circular(999)),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (dot)
          Container(
            width: 6,
            height: 6,
            margin: const EdgeInsets.only(right: 5),
            decoration: BoxDecoration(color: words, shape: BoxShape.circle),
          ),
        if (icon != null) ...[WebIcon(icon!, size: 12, color: words), const SizedBox(width: 5)],
        Flexible(
          child: Text(label, style: type(11, weight: 600, color: words, height: 16.5)),
        ),
      ],
    ),
  );
}

/// A message above a page: no connection, or an action that did not go through.
class Notice extends StatelessWidget {
  const Notice(this.message, {super.key, this.onRetry});

  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => Semantics(
    liveRegion: true,
    child: Container(
      padding: const EdgeInsets.fromLTRB(14, 10, 10, 10),
      decoration: BoxDecoration(
        color: const Color(0xFFFDF3F4),
        border: Border.all(color: const Color(0xFFF1C9D0)),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          const WebIcon('alert', size: 16, color: danger),
          const SizedBox(width: 10),
          Expanded(child: Text(message, style: type(13, height: 18.5))),
          if (onRetry != null) ...[const SizedBox(width: 10), WebButton('Try Again', onPressed: onRetry, height: 34, size: 12.5)],
        ],
      ),
    ),
  );
}
