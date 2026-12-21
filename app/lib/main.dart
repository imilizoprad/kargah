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
      home: const HomePage(),
    );
  }
}

/// Slice-0 placeholder: proves the app builds, runs, and renders on Windows.
/// Replaced by the real open/play flow in Slice 2.
class HomePage extends StatelessWidget {
  /// Creates the home page.
  const HomePage({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Kargah — Adobe Connect player')),
      body: const Center(
        child: Text(
          'Slice 0 scaffold OK. Parser + player land in later slices.',
        ),
      ),
    );
  }
}
