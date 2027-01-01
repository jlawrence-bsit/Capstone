/// The colours and type of the website (static/css/look.css, static/auth/look.css), worked out from the two colours the system sends.
library;

import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';

const ink = Color(0xFF000000);
const muted = Color(0xFF59657A);
const faint = Color(0xFF7B8798);
const line = Color(0xFFD5DDE8);
const danger = Color(0xFFA21E34);

Color mix(Color a, double share, Color b) => Color.lerp(b, a, share)!;

class Look {
  Look({required this.systemName, required this.primary, required this.accent, this.logo, this.background});

  factory Look.from(Map<String, dynamic>? data) => Look(
    systemName: data?['system_name'] as String? ?? 'CCSFP Property Management',
    primary: _hex(data?['primary'], const Color(0xFF000034)),
    accent: _hex(data?['accent'], const Color(0xFF8B0000)),
    logo: data?['logo'] as String?,
    background: data?['background'] as String?,
  );

  final String systemName;
  final Color primary, accent;
  final String? logo, background;

  /// The registered colour itself: buttons and the avatar.
  Color get fill => primary;
  Color get onFill => primary.computeLuminance() < .186 ? Colors.white : Colors.black;

  /// For lines and icons on white: darker when the colour is too light to see there.
  late final Color brand = _tone(primary, (l) => l.clamp(.24, .5), .19);

  /// The dark behind the photo and the name of the system.
  late final Color cover = _tone(primary, (_) => .29, .08);
  late final Color tint = mix(brand, .13, Colors.white);
  late final Color desk = mix(brand, .06, const Color(0xFFF8F9FB));

  static Color _hex(Object? value, Color otherwise) {
    final number = value is String && RegExp(r'^#[0-9a-fA-F]{6}$').hasMatch(value) ? int.tryParse(value.substring(1), radix: 16) : null;
    return number == null ? otherwise : Color(0xFF000000 | number);
  }

  /// oklch(from color, lightness, min(chroma, most), hue), as the stylesheet writes it.
  static Color _tone(Color color, double Function(double) lightness, double most) {
    double linear(double v) => v <= .04045 ? v / 12.92 : math.pow((v + .055) / 1.055, 2.4).toDouble();
    double root(double v) => math.pow(v, 1 / 3).toDouble();
    final r = linear(color.r), g = linear(color.g), b = linear(color.b);
    final l = root(.4122214708 * r + .5363325363 * g + .0514459929 * b);
    final m = root(.2119034982 * r + .6806995451 * g + .1073969566 * b);
    final s = root(.0883024619 * r + .2817188376 * g + .6299787005 * b);
    final light = lightness(.2104542553 * l + .7936177850 * m - .0040720468 * s);
    final a = 1.9779984951 * l - 2.4285922050 * m + .4505937099 * s;
    final bb = .0259040371 * l + .7827717662 * m - .8086757660 * s;
    final chroma = math.sqrt(a * a + bb * bb), keep = chroma > most ? most / chroma : 1.0;
    final x = a * keep, y = bb * keep;
    double cube(double v) => v * v * v;
    final l2 = cube(light + .3963377774 * x + .2158037573 * y);
    final m2 = cube(light - .1055613458 * x - .0638541728 * y);
    final s2 = cube(light - .0894841775 * x - 1.2914855480 * y);
    double shown(double v) {
      final c = v.clamp(0.0, 1.0);
      return c <= .0031308 ? c * 12.92 : 1.055 * math.pow(c, 1 / 2.4) - .055;
    }

    return Color.from(
      alpha: 1,
      red: shown(4.0767416621 * l2 - 3.3077115913 * m2 + .2309699292 * s2),
      green: shown(-1.2684380046 * l2 + 2.6097574011 * m2 - .3413193965 * s2),
      blue: shown(-.0041960863 * l2 - .7034186147 * m2 + 1.7076147010 * s2),
    );
  }
}

TextStyle type(double size, {int weight = 400, Color color = ink, double? height, double spacing = 0}) => TextStyle(
  fontFamily: 'Inter',
  fontFamilyFallback: const ['InterExt'],
  fontSize: size,
  fontWeight: FontWeight.values[weight ~/ 100 - 1],
  color: color,
  height: height == null ? null : height / size,
  letterSpacing: spacing,
  decoration: TextDecoration.none,
);

/// The edge and soft shadow of every panel (--sheet-edge).
const sheetShadow = [
  BoxShadow(color: Color(0x17141A26), spreadRadius: 1),
  BoxShadow(color: Color(0x0A141A26), offset: Offset(0, 1), blurRadius: 2),
  BoxShadow(color: Color(0x1A141A26), offset: Offset(0, 8), blurRadius: 22, spreadRadius: -8),
];

/// Linear gradients over each other, written as in CSS: (degrees, colours, where each starts).
class Gradients extends CustomPainter {
  const Gradients(this.layers);

  final List<(double, List<Color>, List<double>)> layers;

  @override
  void paint(Canvas canvas, Size size) {
    for (final (degrees, colors, stops) in layers) {
      final angle = degrees * math.pi / 180, way = Offset(math.sin(angle), -math.cos(angle));
      final half = (size.width * way.dx.abs() + size.height * way.dy.abs()) / 2, middle = size.center(Offset.zero);
      canvas.drawRect(Offset.zero & size, Paint()..shader = ui.Gradient.linear(middle - way * half, middle + way * half, colors, stops));
    }
  }

  @override
  bool shouldRepaint(Gradients old) => old.layers != layers;
}
