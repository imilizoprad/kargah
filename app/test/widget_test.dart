import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/main.dart';

void main() {
  testWidgets('Slice-0 scaffold renders', (tester) async {
    await tester.pumpWidget(const KargahApp());
    expect(find.text('Kargah — Adobe Connect player'), findsOneWidget);
  });
}
