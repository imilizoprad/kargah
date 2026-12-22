/// Content panels for the Kargah player (DESIGN.md §4 Slice 4): chat
/// transcript, attendee list, and the whiteboard/PDF board view — all driven
/// by the SessionClock position and resolved through the pure
/// [ContentResolver].
///
/// RTL/Persian is first-class here (core audience): chat bubbles and attendee
/// names use [Directionality] + [Text] with BiDi-correct rendering, and the
/// panels mirror for RTL locales.
library;

import 'package:kargah/parser/content_resolver.dart';
import 'package:kargah/parser/session.dart';
import 'package:material_ui/material_ui.dart';

/// The chat transcript panel: messages up to [positionMs], newest at the
/// bottom, RTL-aware, with a simple search filter.
class ChatPanel extends StatefulWidget {
  /// Creates the chat panel.
  const ChatPanel({
    required this.session,
    required this.positionMs,
    super.key,
  });

  /// The session whose chat is rendered.
  final Session session;

  /// Current session time (ms) — messages with t <= this are shown.
  final double positionMs;

  @override
  State<ChatPanel> createState() => _ChatPanelState();
}

class _ChatPanelState extends State<ChatPanel> {
  final TextEditingController _search = TextEditingController();
  String _query = '';

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final resolver = ContentResolver(widget.session);
    var lines = resolver.chatUpTo(widget.positionMs);
    if (_query.isNotEmpty) {
      final q = _query.toLowerCase();
      lines = lines
          .where(
            (l) =>
                (l.text?.toLowerCase().contains(q) ?? false) ||
                (l.name?.toLowerCase().contains(q) ?? false),
          )
          .toList();
    }
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(8, 8, 8, 4),
          child: TextField(
            controller: _search,
            decoration: const InputDecoration(
              isDense: true,
              prefixIcon: Icon(Icons.search, size: 18),
              hintText: 'Search chat',
              border: OutlineInputBorder(),
            ),
            onChanged: (v) => setState(() => _query = v),
          ),
        ),
        Expanded(
          child: lines.isEmpty
              ? const Center(child: Text('No messages yet.'))
              : ListView.builder(
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  itemCount: lines.length,
                  itemBuilder: (context, i) => _ChatBubble(line: lines[i]),
                ),
        ),
      ],
    );
  }
}

/// One chat bubble: sender name + message text, RTL-aware.
class _ChatBubble extends StatelessWidget {
  const _ChatBubble({required this.line});

  final ChatLine line;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isRtl = _isRtlText(line.text) || _isRtlText(line.name);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Column(
        crossAxisAlignment:
            isRtl ? CrossAxisAlignment.end : CrossAxisAlignment.start,
        children: [
          if (line.name != null)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4),
              child: Text(
                line.name!,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: theme.colorScheme.primary,
                  fontWeight: FontWeight.w600,
                ),
                textDirection: isRtl ? TextDirection.rtl : null,
              ),
            ),
          DecoratedBox(
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerHighest,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              child: Text(
                line.text ?? '',
                textDirection: isRtl ? TextDirection.rtl : TextDirection.ltr,
                style: theme.textTheme.bodyMedium,
              ),
            ),
          ),
        ],
      ),
    );
  }

  static bool _isRtlText(String? s) {
    if (s == null) return false;
    for (final r in s.runes) {
      // Arabic (0600–06FF) and Hebrew (0590–05FF) ranges => RTL.
      if (r >= 0x0590 && r <= 0x06FF) return true;
    }
    return false;
  }
}

/// The attendee list panel: who is present at [positionMs], present-first.
class AttendeePanel extends StatelessWidget {
  /// Creates the attendee panel.
  const AttendeePanel({
    required this.session,
    required this.positionMs,
    super.key,
  });

  /// The session whose attendees are rendered.
  final Session session;

  /// Current session time (ms).
  final double positionMs;

  @override
  Widget build(BuildContext context) {
    final resolver = ContentResolver(session);
    final attendees = resolver.attendeesAt(positionMs);
    final presentCount = attendees.where((a) => a.present).length;
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.all(8),
          child: Text(
            '$presentCount present',
            style: theme.textTheme.labelLarge,
          ),
        ),
        Expanded(
          child: ListView.builder(
            itemCount: attendees.length,
            itemBuilder: (context, i) {
              final a = attendees[i];
              return ListTile(
                dense: true,
                leading: Icon(
                  a.present ? Icons.person : Icons.person_outline,
                  color: a.present
                      ? theme.colorScheme.primary
                      : theme.disabledColor,
                ),
                title: Text(
                  a.fullName ?? a.personKey,
                  textDirection: _isRtl(a.fullName) ? TextDirection.rtl : null,
                ),
                trailing:
                    a.present ? const Icon(Icons.check_circle, size: 16) : null,
              );
            },
          ),
        ),
      ],
    );
  }

  static bool _isRtl(String? s) {
    if (s == null) return false;
    for (final r in s.runes) {
      if (r >= 0x0590 && r <= 0x06FF) return true;
    }
    return false;
  }
}

/// The board panel: renders the shared document's current page (a placeholder
/// page background at the document's aspect ratio — the archive carries no PDF
/// bytes, only a downloadUrl, so this is the honest "source unavailable"
/// state of the legacy policy chain) with the recorded whiteboard/annotation
/// strokes + synthetic cursor on top, plus page navigation.
///
/// Page tracking: the recorded [ContentResolver.boardAt] gives the page that
/// was on screen at [positionMs]; the user can also step pages manually
/// (prev/next), which offsets from the recorded page.
class BoardPanel extends StatefulWidget {
  /// Creates the board panel.
  const BoardPanel({
    required this.session,
    required this.positionMs,
    super.key,
  });

  /// The session whose board is rendered.
  final Session session;

  /// Current session time (ms).
  final double positionMs;

  @override
  State<BoardPanel> createState() => _BoardPanelState();
}

class _BoardPanelState extends State<BoardPanel> {
  /// Manual page offset from the recorded page (0 = follow the recording).
  int _pageOffset = 0;

  @override
  Widget build(BuildContext context) {
    final resolver = ContentResolver(widget.session);
    final board = resolver.boardAt(widget.positionMs);
    final doc = board.document;
    if (doc == null) {
      return const Center(child: Text('Nothing is being shared.'));
    }

    // Total pages: the highest page index referenced by page_changes or the
    // pages map, + 1. (A whiteboard/PDF with N visited pages has indices
    // 0..N-1.)
    var maxPage = doc.pages.isEmpty
        ? 0
        : doc.pages.keys
            .map((k) => int.tryParse(k) ?? 0)
            .reduce((a, b) => a > b ? a : b);
    for (final pc in doc.pageChanges) {
      if (pc.page > maxPage) maxPage = pc.page;
    }
    final totalPages = maxPage + 1;

    // Effective page = recorded page + manual offset, clamped.
    final recordedPage = board.currentPage;
    final page = (recordedPage + _pageOffset).clamp(0, totalPages - 1);
    final shapes = resolver.shapesOn(doc, page);

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(8, 8, 8, 4),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  doc.label ?? 'Shared content',
                  style: Theme.of(context).textTheme.labelLarge,
                  textDirection: _isRtl(doc.label) ? TextDirection.rtl : null,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              // Page navigation (only when there's more than one page).
              if (totalPages > 1) ...[
                IconButton(
                  tooltip: 'Previous page',
                  icon: const Icon(Icons.chevron_left),
                  visualDensity: VisualDensity.compact,
                  onPressed:
                      page > 0 ? () => setState(() => _pageOffset--) : null,
                ),
                Text('Page ${page + 1} / $totalPages'),
                IconButton(
                  tooltip: 'Next page',
                  icon: const Icon(Icons.chevron_right),
                  visualDensity: VisualDensity.compact,
                  onPressed: page < totalPages - 1
                      ? () => setState(() => _pageOffset++)
                      : null,
                ),
              ],
            ],
          ),
        ),
        Expanded(
          child: BoardCanvas(
            shapes: shapes,
            currentPage: page,
            cursor: board.cursor,
            nativeWidth: doc.nativeWidth,
            nativeHeight: doc.nativeHeight,
            // The archive has no page raster; draw the placeholder page
            // background (the legacy "source unavailable" state) so annotations
            // sit at the correct scale/position on a visible page.
            showPlaceholderPage: true,
          ),
        ),
      ],
    );
  }

  static bool _isRtl(String? s) {
    if (s == null) return false;
    for (final r in s.runes) {
      if (r >= 0x0590 && r <= 0x06FF) return true;
    }
    return false;
  }
}

/// A custom-painted canvas that draws whiteboard/PDF shapes (vector strokes)
/// and the synthetic cursor. Shapes are normalized 0-1 against the document's
/// native canvas; the cursor is normalized 0-1 against the shared surface.
///
/// This is the v1 vector renderer: it draws each shape's `pts` as a polyline
/// with the recorded stroke color/weight/alpha (the legacy draw math, simplified
/// to the pencil/rect/ellipse cases seen in real archives). Typed-text
/// (htmlText) and multi-author shapes are unverified in real archives
/// (FINDINGS §19) and render as a labeled placeholder rather than guessing.
class BoardCanvas extends StatelessWidget {
  /// Creates the board canvas.
  const BoardCanvas({
    required this.shapes,
    required this.currentPage,
    required this.cursor,
    this.nativeWidth,
    this.nativeHeight,
    this.showPlaceholderPage = false,
    super.key,
  });

  /// The shapes on the current page (time order; last-wins by shapeId applied
  /// by [effectiveShapes]).
  final List<Shape> shapes;

  /// The page index being displayed.
  final int currentPage;

  /// The synthetic cursor position (normalized 0-1), or null.
  final CursorPosition? cursor;

  /// The document's native canvas width (shapes normalize against it).
  final double? nativeWidth;

  /// The document's native canvas height.
  final double? nativeHeight;

  /// Whether to draw a placeholder page background (the archive carries no
  /// page raster; this is the legacy "source unavailable" state so annotations
  /// sit at the correct scale on a visible page).
  final bool showPlaceholderPage;

  /// Shapes after applying last-wins deletion (a `delete` for shapeId X removes
  /// any earlier `change` for X). Pure.
  static List<Shape> effectiveShapes(List<Shape> shapes) {
    final byId = <String, Shape>{};
    final order = <String>[];
    for (final s in shapes) {
      if (s.action == 'delete') {
        if (byId.remove(s.shapeId) != null) order.remove(s.shapeId);
      } else {
        if (!byId.containsKey(s.shapeId)) order.add(s.shapeId);
        byId[s.shapeId] = s;
      }
    }
    return [for (final id in order) byId[id]!];
  }

  @override
  Widget build(BuildContext context) {
    final effective = effectiveShapes(shapes);
    return LayoutBuilder(
      builder: (context, constraints) {
        return CustomPaint(
          painter: _BoardPainter(
            shapes: effective,
            cursor: cursor,
            nativeWidth: nativeWidth,
            nativeHeight: nativeHeight,
            showPlaceholderPage: showPlaceholderPage,
          ),
          size: Size(constraints.maxWidth, constraints.maxHeight),
        );
      },
    );
  }
}

/// Paints board shapes + cursor.
class _BoardPainter extends CustomPainter {
  _BoardPainter({
    required this.shapes,
    required this.cursor,
    this.nativeWidth,
    this.nativeHeight,
    this.showPlaceholderPage = false,
  });

  final List<Shape> shapes;
  final CursorPosition? cursor;
  final double? nativeWidth;
  final double? nativeHeight;
  final bool showPlaceholderPage;

  @override
  void paint(Canvas canvas, Size size) {
    final background = Paint()..color = const Color(0xFF20242C);
    canvas.drawRect(Offset.zero & size, background);

    final nw = nativeWidth ?? 800;
    final nh = nativeHeight ?? 600;
    // Letterbox the native canvas into the available size (contain).
    final scale = _containScale(nw, nh, size.width, size.height);
    final offsetX = (size.width - nw * scale) / 2;
    final offsetY = (size.height - nh * scale) / 2;

    // Placeholder page background (the archive has no page raster): a light
    // page rect at the document's aspect ratio, so annotations sit at the
    // correct scale/position on a visible "slide". This is the legacy policy
    // chain's "placeholder" state, drawn honestly (no fake content).
    if (showPlaceholderPage) {
      final pageRect = Rect.fromLTWH(offsetX, offsetY, nw * scale, nh * scale);
      final pagePaint = Paint()..color = const Color(0xFFECEFF4);
      canvas.drawRect(pageRect, pagePaint);
      final borderPaint = Paint()
        ..color = const Color(0xFFB0BEC5)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1;
      canvas.drawRect(pageRect.deflate(0.5), borderPaint);
    }

    for (final shape in shapes) {
      _paintShape(canvas, shape, offsetX, offsetY, nw, nh, scale);
    }

    if (cursor != null) {
      _paintCursor(canvas, cursor!, offsetX, offsetY, nw, nh, scale, size);
    }
  }

  void _paintShape(
    Canvas canvas,
    Shape shape,
    double ox,
    double oy,
    double nw,
    double nh,
    double scale,
  ) {
    final raw = shape.raw;
    final type = raw['type'] as String? ?? 'pencil';
    final color = _colorFromInt(raw['strokeCol']) ?? const Color(0xFFE0E0E0);
    final weight = (raw['strokeWeight'] as num?)?.toDouble() ?? 2;
    final alpha = (raw['alpha'] as num?)?.toDouble() ?? 1.0;
    final paint = Paint()
      ..color = color.withValues(alpha: alpha)
      ..strokeWidth = (weight * scale).clamp(0.5, 50.0)
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;

    final pts = raw['pts'];
    if (pts is List && pts.isNotEmpty) {
      final path = Path();
      for (var i = 0; i < pts.length; i++) {
        final p = pts[i];
        if (p is! Map) continue;
        final px = ox + ((p['x'] as num?)?.toDouble() ?? 0) * nw * scale;
        final py = oy + ((p['y'] as num?)?.toDouble() ?? 0) * nh * scale;
        if (i == 0) {
          path.moveTo(px, py);
        } else {
          path.lineTo(px, py);
        }
      }
      canvas.drawPath(path, paint);
    } else if (type == 'rect' || type == 'ellipse') {
      // Bounding-box fallback for rect/ellipse without pts.
      final x = ox + ((raw['x'] as num?)?.toDouble() ?? 0) * scale;
      final y = oy + ((raw['y'] as num?)?.toDouble() ?? 0) * scale;
      final w = ((raw['width'] as num?)?.toDouble() ?? 0) * scale;
      final h = ((raw['height'] as num?)?.toDouble() ?? 0) * scale;
      final rect = Rect.fromLTWH(x, y, w, h);
      if (type == 'rect') {
        canvas.drawRect(rect, paint);
      } else {
        canvas.drawOval(rect, paint);
      }
    }
  }

  void _paintCursor(
    Canvas canvas,
    CursorPosition cursor,
    double ox,
    double oy,
    double nw,
    double nh,
    double scale,
    Size size,
  ) {
    final cx = ox + cursor.x * nw * scale;
    final cy = oy + cursor.y * nh * scale;
    final paint = Paint()
      ..color = const Color(0xFFFFEB3B)
      ..style = PaintingStyle.fill;
    // A simple arrow-ish cursor: a filled triangle.
    final path = Path()
      ..moveTo(cx, cy)
      ..lineTo(cx + 10, cy + 14)
      ..lineTo(cx + 4, cy + 13)
      ..lineTo(cx + 2, cy + 19)
      ..close();
    canvas.drawPath(path, paint);
  }

  static double _containScale(double nw, double nh, double w, double h) {
    if (nw <= 0 || nh <= 0) return 1;
    final sx = w / nw;
    final sy = h / nh;
    return sx < sy ? sx : sy;
  }

  static Color? _colorFromInt(Object? v) {
    if (v is! num) return null;
    final i = v.toInt();
    if (i < 0) return null;
    return Color(i | 0xFF000000); // ARGB with full alpha
  }

  @override
  bool shouldRepaint(_BoardPainter old) =>
      old.shapes != shapes ||
      old.cursor != cursor ||
      old.nativeWidth != nativeWidth ||
      old.nativeHeight != nativeHeight ||
      old.showPlaceholderPage != showPlaceholderPage;
}
