import 'package:kargah/ui/home_screen.dart';
import 'package:material_ui/material_ui.dart';

/// Kargah (کارگاه) — open an Adobe Connect recording archive and watch it.
void main() {
  runApp(const KargahApp());
}

/// Root of the Kargah application.
class KargahApp extends StatelessWidget {
  /// Creates the root widget.
  const KargahApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Kargah',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF3D5AFE)),
        useMaterial3: true,
      ),
      home: const HomeScreen(),
    );
  }
}
