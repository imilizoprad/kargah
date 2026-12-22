/// The faithful room stage (DESIGN.md §4 Slice 2, §8): renders an open
/// Session's room — pods at their **real recorded positions** on the
/// 791×560 reference canvas, with real z-order (depth) and visibility windows
/// — driven by the SessionClock.
///
/// This is the "instant open → see the room" slice. It is pure presentation
/// over the immutable [Session] + a position provider; it owns no parsing and
/// no media. Playback (Slice 3b) attaches underneath via MediaKitBackend;
/// this stage is what the user sees the moment an archive opens.
///
/// Layout model (from docs/FINDINGS.md #14, the confirmed coordinate system):
/// - The room is a reference canvas `room.width × room.height` (791×560 in
///   every session seen). Every pod's x/y/w/h is in those same absolute units.
/// - Per-pod geometry is a time-ordered list of patches; at session time t the
///   effective geometry is the latest patch at or before t (snapshots give the
///   initial position, podMoved/podSized/podDepthChanged deltas update it).
/// - Visibility windows decide whether a pod is on screen at t.
library;

import 'package:kargah/parser/session.dart';
import 'package:material_ui/material_ui.dart';

/// The effective geometry of a pod at a given session time (latest patch ≤ t).
class PodGeometry {
  /// Creates a resolved geometry.
  const PodGeometry({
    required this.x,
    required this.y,
    required this.w,
    required this.h,
    required this.depth,
  });

  /// X position in room units.
  final double x;

  /// Y position in room units.
  final double y;

  /// Width in room units.
  final double w;

  /// Height in room units.
  final double h;

  /// Stacking depth (z-order).
  final double depth;
}

/// Pure resolver: computes each visible pod's effective geometry + visibility
/// at a given session time. No Flutter, no media — unit-testable.
class RoomLayoutResolver {
  /// Creates a resolver for [session].
  RoomLayoutResolver(this.session);

  /// The session whose room is resolved.
  final Session session;

  /// Whether [podKey] is visible at [tMs] (has a visibility window covering t,
  /// or no windows at all → treat as visible-from-first-geometry).
  bool isVisible(String podKey, double tMs) {
    final windows = session.room.visibility[podKey];
    if (windows == null || windows.isEmpty) return true;
    for (final win in windows) {
      final starts = tMs >= win.startMs;
      final ends = win.endMs == null || tMs < win.endMs!;
      if (starts && ends) return true;
    }
    return false;
  }

  /// The effective geometry of [podKey] at [tMs], or null if it has no
  /// geometry patch at or before t.
  PodGeometry? geometryAt(String podKey, double tMs) {
    final patches = session.room.geometry[podKey];
    if (patches == null || patches.isEmpty) return null;
    // Latest patch with t <= tMs.
    GeometryPatch? latest;
    for (final p in patches) {
      if (p.t <= tMs && (latest == null || p.t >= latest.t)) {
        latest = p;
      }
    }
    if (latest == null) return null;
    // Patches are incremental (a podMoved carries only x/y, a podSized only
    // w/h), so fold forward from the first patch to accumulate fields.
    var x = 0.0;
    var y = 0.0;
    var w = 0.0;
    var h = 0.0;
    var depth = 0.0;
    for (final p in patches) {
      if (p.t > tMs) break;
      x = p.x ?? x;
      y = p.y ?? y;
      w = p.w ?? w;
      h = p.h ?? h;
      depth = p.depth ?? depth;
    }
    return PodGeometry(x: x, y: y, w: w, h: h, depth: depth);
  }

  /// All pods visible at [tMs], sorted by depth (ascending → painter's order,
  /// higher depth drawn on top).
  List<VisiblePod> visiblePodsAt(double tMs) {
    final result = <VisiblePod>[];
    session.pods.forEach((podKey, pod) {
      if (podKey == '_unresolved_streams') return;
      if (!isVisible(podKey, tMs)) return;
      final geo = geometryAt(podKey, tMs);
      if (geo == null) return; // no geometry yet → not placeable
      result.add(VisiblePod(pod: pod, geometry: geo));
    });
    result.sort((a, b) => a.geometry.depth.compareTo(b.geometry.depth));
    return result;
  }
}

/// A pod that is visible at a given time, with its resolved geometry.
class VisiblePod {
  /// Creates a visible-pod record.
  const VisiblePod({required this.pod, required this.geometry});

  /// The pod.
  final Pod pod;

  /// Its effective geometry at the resolved time.
  final PodGeometry geometry;
}

/// The room stage widget: paints pods as positioned boxes over the reference
/// canvas, scaled to fit the available space, at session time [positionMs].
///
/// [onPodTap] is called when a pod is tapped (Slice 4 will use it to focus a
/// pod / open its panel). [podBuilder] optionally overrides a pod's visual
/// (e.g. to embed a live video surface for a Share pod); when null, a labeled
/// placeholder is drawn.
class RoomStage extends StatelessWidget {
  /// Creates the room stage.
  const RoomStage({
    required this.session,
    required this.positionMs,
    super.key,
    this.onPodTap,
    this.podBuilder,
    this.showLabels = true,
  });

  /// The session whose room is rendered.
  final Session session;

  /// Current session time (ms) — drives geometry + visibility.
  final double positionMs;

  /// Called when a pod is tapped.
  final void Function(Pod pod)? onPodTap;

  /// Optional per-pod visual override. Return null to use the default
  /// placeholder.
  final Widget? Function(BuildContext, Pod, Rect)? podBuilder;

  /// Whether to draw pod name labels (Slice 5 may tie this to a setting).
  final bool showLabels;

  @override
  Widget build(BuildContext context) {
    final resolver = RoomLayoutResolver(session);
    final visible = resolver.visiblePodsAt(positionMs);
    final canvasW = session.room.width ?? 791;
    final canvasH = session.room.height ?? 560;

    return LayoutBuilder(
      builder: (context, constraints) {
        // Scale the reference canvas to fit, preserving aspect (letterbox).
        final scale = _fitScale(
          canvasW: canvasW,
          canvasH: canvasH,
          availW: constraints.maxWidth,
          availH: constraints.maxHeight,
        );
        final stageW = canvasW * scale;
        final stageH = canvasH * scale;
        return Center(
          child: SizedBox(
            width: stageW,
            height: stageH,
            child: ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: ColoredBox(
                color: const Color(0xFF1A1D24),
                child: Stack(
                  children: [
                    for (final vp in visible)
                      _PodBox(
                        vp: vp,
                        scale: scale,
                        canvasW: canvasW,
                        canvasH: canvasH,
                        showLabel: showLabels,
                        onTap:
                            onPodTap == null ? null : () => onPodTap!(vp.pod),
                        podBuilder: podBuilder,
                      ),
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }

  static double _fitScale({
    required double canvasW,
    required double canvasH,
    required double availW,
    required double availH,
  }) {
    if (canvasW <= 0 || canvasH <= 0) return 1;
    final sx = availW / canvasW;
    final sy = availH / canvasH;
    return sx < sy ? sx : sy;
  }
}

/// One pod rendered as an absolutely-positioned box on the stage.
class _PodBox extends StatelessWidget {
  const _PodBox({
    required this.vp,
    required this.scale,
    required this.canvasW,
    required this.canvasH,
    required this.showLabel,
    this.onTap,
    this.podBuilder,
  });

  final VisiblePod vp;
  final double scale;
  final double canvasW;
  final double canvasH;
  final bool showLabel;
  final VoidCallback? onTap;
  final Widget? Function(BuildContext, Pod, Rect)? podBuilder;

  @override
  Widget build(BuildContext context) {
    final g = vp.geometry;
    final rect = Rect.fromLTWH(
      g.x * scale,
      g.y * scale,
      g.w * scale,
      g.h * scale,
    );
    // Clip to the canvas (a pod dragged partly off-edge shouldn't overflow).
    final clipped = rect.intersect(
      Rect.fromLTWH(0, 0, canvasW * scale, canvasH * scale),
    );
    if (clipped.isEmpty) return const SizedBox.shrink();

    final custom = podBuilder?.call(context, vp.pod, clipped);
    final child = custom ?? _defaultPodVisual(vp.pod, clipped, showLabel);

    return Positioned.fromRect(
      rect: clipped,
      child: GestureDetector(
        onTap: onTap,
        child: DecoratedBox(
          decoration: BoxDecoration(
            border: Border.all(color: const Color(0xFF3A3F4B), width: 1),
            borderRadius: BorderRadius.circular(4),
          ),
          child: child,
        ),
      ),
    );
  }

  static Widget _defaultPodVisual(Pod pod, Rect rect, bool showLabel) {
    final name = pod.podName ?? pod.podType ?? pod.podKey;
    final typeColor = _colorForType(pod.podType);
    return DecoratedBox(
      decoration: BoxDecoration(
        color: typeColor.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(3),
      ),
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(6),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              showLabel ? name : '',
              textAlign: TextAlign.center,
              style: TextStyle(
                color: typeColor,
                fontSize: 14,
                fontWeight: FontWeight.w600,
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ),
      ),
    );
  }

  static Color _colorForType(String? type) {
    switch (type) {
      case 'FtContent':
        return const Color(0xFF4FC3F7); // share/slides — blue
      case 'FtChat':
        return const Color(0xFF81C784); // chat — green
      case 'FtStage':
        return const Color(0xFFFFB74D); // webcam/stage — amber
      case 'FtPeopleList':
        return const Color(0xFFBA68C8); // attendees — purple
      default:
        return const Color(0xFF90A4AE); // other — grey
    }
  }
}
