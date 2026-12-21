/// Kargah theme + typography (DESIGN.md §8, DECISIONS D9): Persian/RTL
/// first-class. A single theme factory wires the bundled **Vazirmatn** family
/// (offline, no runtime font fetch — the product is offline-first) into both
/// the English/LTR and Persian/RTL experiences, with Material 3 color schemes.
///
/// The two experiences are *complete and dedicated*, never a blend (the old
/// project's "v16 bilingual by design" rule, kept because blended LTR/RTL
/// layouts are where RTL UIs actually break).
library;

import 'package:material_ui/material_ui.dart';

/// The bundled Vazirmatn font family name (see pubspec.yaml `fonts:`).
const String kPersianFontFamily = 'Vazirmatn';

/// Builds the Kargah [ThemeData] for the given [brightness].
///
/// The widget tree sets [Directionality] per region for mirroring; this factory
/// is about type + color. Vazirmatn is applied to every text role so Persian,
/// Arabic, and Latin scripts all render in the bundled face (offline-first).
ThemeData kargahTheme(Brightness brightness) {
  final scheme = ColorScheme.fromSeed(
    seedColor: const Color(0xFF3D5AFE), // Kargah blue
    brightness: brightness,
  );

  final base = ThemeData(
    colorScheme: scheme,
    useMaterial3: true,
    brightness: brightness,
  );

  final textTheme = base.textTheme.apply(fontFamily: kPersianFontFamily);
  final primaryTextTheme =
      base.primaryTextTheme.apply(fontFamily: kPersianFontFamily);

  return base.copyWith(
    textTheme: textTheme,
    primaryTextTheme: primaryTextTheme,
    appBarTheme: AppBarTheme(
      backgroundColor: brightness == Brightness.dark
          ? const Color(0xFF15171C)
          : scheme.surface,
      foregroundColor: scheme.onSurface,
      centerTitle: false,
    ),
  );
}
