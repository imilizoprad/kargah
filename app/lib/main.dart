import 'package:kargah/ui/home_screen.dart';
import 'package:kargah/ui/theme.dart';
import 'package:material_ui/material_ui.dart';
import 'package:media_kit/media_kit.dart';

/// Kargah (کارگاه) — open an Adobe Connect recording archive and watch it.
void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // Initialize media_kit's native backend. On Windows this locates the
  // libmpv-2.dll bundled next to the exe by
  // media_kit_libs_windows_video_pinned (a 2026 official mpv build with the
  // VP6 + Nellymoser decoders Adobe Connect recordings need). If libmpv is
  // somehow missing, this throws — caught below so the app still opens (room +
  // panels work; only live video is unavailable) instead of crashing.
  try {
    MediaKit.ensureInitialized();
  } on Object catch (_) {
    // Playback degrades gracefully; HomeScreen reports it on open.
  }
  runApp(const KargahApp());
}

/// Root of the Kargah application.
///
/// Theme + locale come from [KargahApp]: light/dark follow the system, and the
/// locale drives the dedicated LTR/English vs RTL/Persian experience (DECISIONS
/// D9). [localeOverride] lets tests (and, later, a settings toggle) pin a
/// specific experience.
class KargahApp extends StatelessWidget {
  /// Creates the root widget. [localeOverride] pins the UI language/direction
  /// (null = follow the system locale).
  const KargahApp({this.localeOverride, super.key});

  /// An explicit locale to use (e.g. `Locale('fa')` for the Persian experience,
  /// `Locale('en')` for English). Null follows the system.
  final Locale? localeOverride;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Kargah',
      debugShowCheckedModeBanner: false,
      locale: localeOverride,
      supportedLocales: const [Locale('en'), Locale('fa')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      theme: kargahTheme(Brightness.light),
      darkTheme: kargahTheme(Brightness.dark),
      home: const HomeScreen(),
    );
  }
}
