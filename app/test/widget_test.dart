import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/main.dart';

void main() {
  testWidgets('Kargah home screen renders the open-archive empty state',
      (tester) async {
    await tester.pumpWidget(const KargahApp());
    // The empty state prompts to open an archive.
    expect(
      find.text('Open an Adobe Connect recording to watch it.'),
      findsOneWidget,
    );
    expect(find.text('Open archive (.zip)'), findsOneWidget);
  });
}
