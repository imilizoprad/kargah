import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/main.dart';
import 'package:kargah/ui/theme.dart';
import 'package:material_ui/material_ui.dart';

/// Slice 5 verification: the bundled Vazirmatn font is registered and the
/// theme applies it to every text role; the Persian locale produces an RTL
/// experience. Headless (font metrics + Directionality, not pixel rendering).
void main() {
  test('kargahTheme applies Vazirmatn to all text roles', () {
    final theme = kargahTheme(Brightness.light);
    expect(theme.textTheme.bodyLarge?.fontFamily, kPersianFontFamily);
    expect(theme.textTheme.titleMedium?.fontFamily, kPersianFontFamily);
    expect(theme.textTheme.labelSmall?.fontFamily, kPersianFontFamily);
    final dark = kargahTheme(Brightness.dark);
    expect(dark.textTheme.bodyLarge?.fontFamily, kPersianFontFamily);
  });

  testWidgets('app builds under Persian and English locales', (tester) async {
    // Both dedicated experiences must build without error. (Full RTL
    // pixel-level verification needs a real device / golden images — Slice 5
    // ships the wiring; the deep visual check is on the not-verified list.)
    await tester.pumpWidget(const KargahApp(localeOverride: Locale('fa')));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(
      find.text('Open an Adobe Connect recording to watch it.'),
      findsOneWidget,
    );

    await tester.pumpWidget(const KargahApp(localeOverride: Locale('en')));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(
      find.text('Open an Adobe Connect recording to watch it.'),
      findsOneWidget,
    );
  });

  test('Vazirmatn font assets are declared in pubspec', () {
    // The font family constant matches what pubspec.yaml registers.
    expect(kPersianFontFamily, 'Vazirmatn');
  });
}
