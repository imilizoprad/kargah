/// The Kargah home / player screen (DESIGN.md §4 Slice 2): open an Adobe
/// Connect recording archive (.zip), parse it into a [Session], and show the
/// faithful room stage driven by the [SessionClock].
///
/// This is the "instant open → see the room" slice. It wires together:
///   file_picker (choose a zip)  →  openArchive + buildSession (parser)
///   →  RoomStage (faithful layout)  +  transport controls (SessionClock).
///
/// Playback (media_kit/libmpv) is attached in Slice 3b's backend; this screen
/// renders the room and drives the clock so the UI is fully interactive even
/// before a video surface is mounted.
library;

import 'dart:async';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:kargah/parser/amf0.dart';
import 'package:kargah/parser/archive.dart';
import 'package:kargah/parser/extractor.dart';
import 'package:kargah/parser/scene_builder.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/player/media_backend.dart';
import 'package:kargah/player/session_clock.dart';
import 'package:kargah/player/shortcuts.dart';
import 'package:kargah/ui/content_panels.dart';
import 'package:kargah/ui/room_stage.dart';
import 'package:material_ui/material_ui.dart';
import 'package:media_kit_video/media_kit_video.dart';

/// The home screen: an open-archive button + the room stage once a session is
/// loaded.
class HomeScreen extends StatefulWidget {
  /// Creates the home screen.
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  Session? _session;
  SessionClock? _clock;
  String? _archiveName;
  String? _statusMessage;
  bool _busy = false;

  // Slice 4 content panels: which panel is shown beside the stage.
  int _panelIndex = 0; // 0 = chat, 1 = people, 2 = board
  bool _panelVisible = true;

  // Live playback (Slice 3b backend + the Share-pod video surface).
  MediaKitBackend? _backend;
  String? _extractedDir;
  VideoController? _videoController;
  bool _mediaReady = false;

  @override
  void dispose() {
    _clock?.dispose();
    // Fire-and-forget: dispose is synchronous; the backend's async teardown
    // (player.dispose) runs in the background. Nothing depends on its result.
    unawaited(_backend?.dispose() ?? Future<void>.value());
    // Clean up the extracted temp dir (best-effort; ignore failures).
    final dir = _extractedDir;
    if (dir != null) {
      try {
        Directory(dir).deleteSync(recursive: true);
      } on Object catch (_) {}
    }
    super.dispose();
  }

  Future<void> _openArchive() async {
    setState(() {
      _busy = true;
      _statusMessage = null;
    });
    try {
      final results = await FilePicker.pickFiles(
        type: FileType.custom,
        allowedExtensions: const ['zip'],
        dialogTitle: 'Open an Adobe Connect recording archive',
      );
      final path = results.isEmpty ? null : results.single.path;
      if (path == null) {
        if (mounted) setState(() => _busy = false);
        return;
      }
      await _loadArchive(path);
    } on Object catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _statusMessage = 'Could not open archive: $e';
        });
      }
    }
  }

  Future<void> _loadArchive(String path) async {
    final file = File(path);
    final bytes = await file.readAsBytes();
    final opened = openArchive(bytes, sourceName: file.uri.pathSegments.last);

    final messages = <String, List<ScriptMessage>>{};
    final errors = <ParseError>[];
    for (final stream in opened.streams.values) {
      messages[stream.name] = decodeStreamMessages(stream, errors: errors);
    }
    final session = buildSession(messages);

    _clock?.dispose();
    await _backend?.dispose();
    final clock = SessionClock(session)..addListener(_onClockTick);

    // Extract the archive's stream files to a temp dir so the media layer can
    // open each A/V segment by path (live video in the Share pod).
    final extractDir = await Directory.systemTemp.createTemp('kargah_');
    final extraction = await extractArchiveToDisk(opened, extractDir.path);
    if (extraction.errors.isNotEmpty && mounted) {
      // Non-fatal: some streams failed to write; playback degrades for those.
      // The status banner already reflects archive-level warnings.
      debugPrint('extract warnings: ${extraction.errors.join('; ')}');
    }

    if (!mounted) return;
    setState(() {
      _session = session;
      _clock = clock;
      _archiveName = file.uri.pathSegments.last;
      _extractedDir = extractDir.path;
      _busy = false;
      _mediaReady = false;
      _statusMessage = opened.errors.isEmpty
          ? null
          : 'Opened with ${opened.errors.length} warning(s): '
              '${opened.errors.first.error}';
    });

    // Start the playback backend (opens the active segment, follows the clock).
    // Guarded: if libmpv is unavailable (e.g. a dev machine without it), the
    // app still shows the room + panels; only live video is unavailable.
    try {
      final backend = MediaKitBackend(
        session: session,
        extractedDir: extractDir.path,
        onSegmentMissing: (streamFile, trackId) {
          if (mounted) {
            setState(() {
              _statusMessage = 'Missing media segment: $streamFile';
            });
          }
        },
      );
      _backend = backend;
      await backend.start(clock);
      if (mounted) setState(() => _mediaReady = true);
    } on Object catch (e) {
      if (mounted) {
        setState(() {
          _statusMessage = 'Playback unavailable (libmpv?): $e';
        });
      }
    }
  }

  void _onClockTick() {
    if (mounted) setState(() {});
  }

  /// Handles a key event (new Flutter KeyEvent API): maps it via [keyToAction]
  /// and runs the action. Returns [KeyEventResult.handled] when consumed.
  KeyEventResult _handleKey(FocusNode node, KeyEvent event) {
    final clock = _clock;
    if (clock == null || _session == null) return KeyEventResult.ignored;
    if (event is! KeyDownEvent) return KeyEventResult.ignored;
    final isMeta = HardwareKeyboard.instance.logicalKeysPressed.any(
      (k) =>
          k == LogicalKeyboardKey.controlLeft ||
          k == LogicalKeyboardKey.controlRight ||
          k == LogicalKeyboardKey.metaLeft ||
          k == LogicalKeyboardKey.metaRight,
    );
    final isShift = HardwareKeyboard.instance.isShiftPressed;
    final action = keyToAction(
      key: event.logicalKey,
      isMetaOrCtrl: isMeta,
      isShift: isShift,
    );
    if (action == null) return KeyEventResult.ignored;
    _runAction(action, clock);
    return KeyEventResult.handled;
  }

  /// Executes a mapped [PlayerAction] against [clock] (+ UI state).
  void _runAction(PlayerAction action, SessionClock clock) {
    switch (action) {
      case PlayerAction.togglePlay:
        clock.togglePlay();
      case PlayerAction.seekBackward:
        clock.seekBy(-10000);
      case PlayerAction.seekForward:
        clock.seekBy(10000);
      case PlayerAction.goToStart:
        clock.seekTo(0);
      case PlayerAction.goToEnd:
        clock.seekTo(clock.durationMs);
      case PlayerAction.speedUp:
        clock.setSpeed(clock.speed + 0.25);
      case PlayerAction.speedDown:
        clock.setSpeed(clock.speed - 0.25);
      case PlayerAction.toggleMute:
      case PlayerAction.toggleFullscreen:
      case PlayerAction.screenshot:
        // Wired in a later slice (audio surface / cinema / frame grab).
        break;
      case PlayerAction.toggleChat:
        setState(() {
          _panelIndex = 0;
          _panelVisible = !_panelVisible || _panelIndex != 0;
        });
      case PlayerAction.togglePeople:
        setState(() {
          _panelIndex = 1;
          _panelVisible = !_panelVisible || _panelIndex != 1;
        });
      case PlayerAction.toggleBoard:
        setState(() {
          _panelIndex = 2;
          _panelVisible = !_panelVisible || _panelIndex != 2;
        });
      case PlayerAction.showHelp:
        _showHelp(context);
    }
  }

  void _showHelp(BuildContext context) {
    showAboutDialog(
      context: context,
      applicationName: 'Kargah',
      applicationVersion: '0.1.0',
      children: [
        const Text('Keyboard shortcuts:'),
        const SizedBox(height: 8),
        for (final entry in const [
          (PlayerAction.togglePlay, 'Space / K'),
          (PlayerAction.seekBackward, '← / J'),
          (PlayerAction.seekForward, '→ / L'),
          (PlayerAction.goToStart, 'Home'),
          (PlayerAction.goToEnd, 'End'),
          (PlayerAction.speedDown, 'Shift+←'),
          (PlayerAction.speedUp, 'Shift+→'),
          (PlayerAction.toggleChat, 'C'),
          (PlayerAction.togglePeople, 'P'),
          (PlayerAction.toggleBoard, 'B'),
          (PlayerAction.toggleMute, 'M / Ctrl+M'),
          (PlayerAction.toggleFullscreen, 'Ctrl+F'),
          (PlayerAction.showHelp, '? / Ctrl+/'),
        ])
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Text('${entry.$2}  —  ${actionLabel(entry.$1)}'),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final session = _session;
    final clock = _clock;
    return Scaffold(
      appBar: AppBar(
        title: Text(
          _archiveName == null ? 'Kargah' : 'Kargah — $_archiveName',
          overflow: TextOverflow.ellipsis,
        ),
        actions: [
          if (session != null && clock != null)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8),
              child: Center(
                child: Text(
                  _formatMs(clock.positionMs),
                  style: Theme.of(context).textTheme.labelLarge,
                ),
              ),
            ),
          IconButton(
            tooltip: 'Open archive',
            icon: const Icon(Icons.folder_open),
            onPressed: _busy ? null : _openArchive,
          ),
        ],
      ),
      body: Focus(
        autofocus: true,
        onKeyEvent: _handleKey,
        child: _buildBody(context, session, clock),
      ),
      bottomNavigationBar: session != null && clock != null
          ? _buildTransport(context, clock)
          : null,
    );
  }

  Widget _buildBody(
    BuildContext context,
    Session? session,
    SessionClock? clock,
  ) {
    if (_busy) {
      return const Center(child: CircularProgressIndicator());
    }
    if (session == null || clock == null) {
      return _EmptyState(onOpen: _openArchive, status: _statusMessage);
    }
    final statusBanner = _statusMessage != null
        ? Material(
            color: Theme.of(context).colorScheme.errorContainer,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              child: Text(
                _statusMessage!,
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onErrorContainer,
                ),
              ),
            ),
          )
        : const SizedBox.shrink();

    return Column(
      children: [
        statusBanner,
        Expanded(
          child: LayoutBuilder(
            builder: (context, constraints) {
              final wide = constraints.maxWidth >= 700;
              final stage = RoomStage(
                session: session,
                positionMs: clock.positionMs,
                onPodTap: (pod) {
                  final label = pod.podName ?? pod.podType ?? pod.podKey;
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(content: Text('Pod: $label')),
                  );
                },
                podBuilder: _buildPodVisual,
              );
              if (!wide) {
                return _StageWithPanelButton(
                  stage: stage,
                  session: session,
                  positionMs: clock.positionMs,
                  onOpenPanel: (index) => _openPanelSheet(
                    context,
                    session,
                    clock,
                    index,
                  ),
                );
              }
              return Row(
                children: [
                  Expanded(child: stage),
                  if (_panelVisible)
                    SizedBox(
                      width: 320,
                      child: _PanelColumn(
                        session: session,
                        positionMs: clock.positionMs,
                        index: _panelIndex,
                        onSelect: (i) => setState(() => _panelIndex = i),
                        onToggle: () => setState(() => _panelVisible = false),
                      ),
                    )
                  else
                    _PanelReopenButton(
                      onReopen: () => setState(() => _panelVisible = true),
                    ),
                ],
              );
            },
          ),
        ),
      ],
    );
  }

  void _openPanelSheet(
    BuildContext context,
    Session session,
    SessionClock clock,
    int index,
  ) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => DraggableScrollableSheet(
        initialChildSize: 0.6,
        minChildSize: 0.3,
        maxChildSize: 0.95,
        expand: false,
        builder: (_, controller) => _PanelColumn(
          session: session,
          positionMs: clock.positionMs,
          index: index,
          onSelect: (i) => setState(() => _panelIndex = i),
          onToggle: () => Navigator.of(sheetContext).pop(),
          scrollController: controller,
        ),
      ),
    );
  }

  /// Builds a pod's visual: the Share pod (FtContent) gets a live video
  /// surface once media is ready; every other pod uses the stage default.
  ///
  /// The video surface is driven by the [MediaKitBackend]'s player via a
  /// [VideoController] (media_kit_video). When media isn't available (no
  /// libmpv, or no active share segment), this returns null so [RoomStage]
  /// falls back to its labeled placeholder — graceful degradation.
  Widget? _buildPodVisual(BuildContext context, Pod pod, Rect rect) {
    if (pod.podType != 'FtContent') return null; // only the Share pod has video
    final backend = _backend;
    if (backend == null || !_mediaReady) return null;
    final player = backend.player;
    // Create (once) a VideoController bound to the backend's player. Attaching
    // it flips mpv to vid=auto + enables rendering into the texture.
    _videoController ??= VideoController(player);
    return SharePodVideo(controller: _videoController!, rect: rect);
  }

  Widget _buildTransport(BuildContext context, SessionClock clock) {
    return BottomAppBar(
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          IconButton(
            tooltip: 'Seek back 10s',
            icon: const Icon(Icons.replay_10),
            onPressed: () => clock.seekBy(-10000),
          ),
          IconButton(
            tooltip: clock.playing ? 'Pause' : 'Play',
            icon: Icon(clock.playing ? Icons.pause : Icons.play_arrow),
            iconSize: 40,
            onPressed: clock.togglePlay,
          ),
          IconButton(
            tooltip: 'Seek forward 10s',
            icon: const Icon(Icons.forward_10),
            onPressed: () => clock.seekBy(10000),
          ),
          const SizedBox(width: 24),
          Expanded(
            child: Slider(
              value: clock.durationMs <= 0
                  ? 0
                  : clock.positionMs.clamp(0, clock.durationMs),
              max: clock.durationMs <= 0 ? 1 : clock.durationMs,
              divisions: clock.durationMs <= 0
                  ? null
                  : (clock.durationMs / 1000).round().clamp(1, 100000),
              label: _formatMs(clock.positionMs),
              onChanged: (v) => clock.seekTo(v),
            ),
          ),
          const SizedBox(width: 8),
          Text(_formatMs(clock.durationMs)),
          const SizedBox(width: 16),
        ],
      ),
    );
  }

  static String _formatMs(double ms) {
    final totalSec = (ms / 1000).round();
    final h = totalSec ~/ 3600;
    final m = (totalSec % 3600) ~/ 60;
    final s = totalSec % 60;
    final mm = m.toString().padLeft(2, '0');
    final ss = s.toString().padLeft(2, '0');
    return h > 0 ? '$h:$mm:$ss' : '$m:$ss';
  }
}

/// The empty state: a friendly prompt to open an archive.
class _EmptyState extends StatelessWidget {
  const _EmptyState({required this.onOpen, this.status});

  final VoidCallback onOpen;
  final String? status;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            Icons.movie_filter_outlined,
            size: 72,
            color: Theme.of(context).colorScheme.primary.withValues(alpha: 0.6),
          ),
          const SizedBox(height: 16),
          Text(
            'Open an Adobe Connect recording to watch it.',
            style: Theme.of(context).textTheme.titleMedium,
            textAlign: TextAlign.center,
          ),
          if (status != null) ...[
            const SizedBox(height: 8),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 32),
              child: Text(
                status!,
                style: Theme.of(context).textTheme.bodySmall,
                textAlign: TextAlign.center,
              ),
            ),
          ],
          const SizedBox(height: 24),
          FilledButton.icon(
            onPressed: onOpen,
            icon: const Icon(folderIcon),
            label: const Text('Open archive (.zip)'),
          ),
        ],
      ),
    );
  }

  static const IconData folderIcon = Icons.folder_open;
}

/// Stage + a button that opens the content panels as a bottom sheet (narrow /
/// mobile layout).
class _StageWithPanelButton extends StatelessWidget {
  const _StageWithPanelButton({
    required this.stage,
    required this.session,
    required this.positionMs,
    required this.onOpenPanel,
  });

  final Widget stage;
  final Session session;
  final double positionMs;
  final void Function(int index) onOpenPanel;

  @override
  Widget build(BuildContext context) {
    return Stack(
      children: [
        Positioned.fill(child: stage),
        Positioned(
          right: 12,
          bottom: 12,
          child: Wrap(
            spacing: 8,
            children: [
              _PanelFab(
                icon: Icons.chat_bubble_outline,
                label: 'Chat',
                onTap: () => onOpenPanel(0),
              ),
              _PanelFab(
                icon: Icons.people_outline,
                label: 'People',
                onTap: () => onOpenPanel(1),
              ),
              _PanelFab(
                icon: Icons.draw_outlined,
                label: 'Board',
                onTap: () => onOpenPanel(2),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// A small FAB-like button for opening a panel.
class _PanelFab extends StatelessWidget {
  const _PanelFab({
    required this.icon,
    required this.label,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => FloatingActionButton(
        heroTag: label,
        mini: true,
        onPressed: onTap,
        tooltip: label,
        child: Icon(icon),
      );
}

/// The desktop side panel: a segmented switcher (Chat / People / Board) + the
/// selected panel content, driven by [positionMs].
class _PanelColumn extends StatelessWidget {
  const _PanelColumn({
    required this.session,
    required this.positionMs,
    required this.index,
    required this.onSelect,
    required this.onToggle,
    this.scrollController,
  });

  final Session session;
  final double positionMs;
  final int index;
  final ValueChanged<int> onSelect;
  final VoidCallback onToggle;
  final ScrollController? scrollController;

  static const List<(IconData, String, int)> _tabs = [
    (Icons.chat_bubble_outline, 'Chat', 0),
    (Icons.people_outline, 'People', 1),
    (Icons.draw_outlined, 'Board', 2),
  ];

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Material(
          color: Theme.of(context).colorScheme.surfaceContainerHighest,
          child: Row(
            children: [
              for (final tab in _tabs)
                Expanded(
                  child: _PanelTab(
                    icon: tab.$1,
                    label: tab.$2,
                    selected: index == tab.$3,
                    onTap: () => onSelect(tab.$3),
                  ),
                ),
              IconButton(
                tooltip: 'Hide panel',
                icon: const Icon(Icons.chevron_right),
                onPressed: onToggle,
              ),
            ],
          ),
        ),
        Expanded(
          child: switch (index) {
            1 => AttendeePanel(session: session, positionMs: positionMs),
            2 => BoardPanel(session: session, positionMs: positionMs),
            _ => ChatPanel(session: session, positionMs: positionMs),
          },
        ),
      ],
    );
  }
}

/// The slim reopen button shown when the desktop panel is hidden.
class _PanelReopenButton extends StatelessWidget {
  const _PanelReopenButton({required this.onReopen});

  final VoidCallback onReopen;

  @override
  Widget build(BuildContext context) => SizedBox(
        width: 32,
        child: verticalIconButton(context, onReopen),
      );

  static Widget verticalIconButton(
    BuildContext context,
    VoidCallback onPressed,
  ) =>
      IconButton(
        tooltip: 'Show panel',
        icon: const Icon(Icons.chevron_left),
        onPressed: onPressed,
      );
}

/// One segment of the panel switcher.
class _PanelTab extends StatelessWidget {
  const _PanelTab({
    required this.icon,
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Material(
      color: selected
          ? theme.colorScheme.secondaryContainer
          : theme.colorScheme.surfaceContainerHighest,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 10),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                icon,
                size: 18,
                color: selected ? theme.colorScheme.onSecondaryContainer : null,
              ),
              Text(label, style: theme.textTheme.labelSmall),
            ],
          ),
        ),
      ),
    );
  }
}

/// The live video surface for the Share pod: renders the [MediaKitBackend]'s
/// player output into a media_kit_video [Video] texture, fitted into the pod's
/// rectangle on the room stage.
///
/// This is the UI half of the Slice 3b playback path: the backend owns the
/// player + segment scheduling; this widget just presents its frames. When the
/// backend has no active video segment, [Video] shows mpv's own empty state.
class SharePodVideo extends StatelessWidget {
  /// Creates the Share-pod video surface.
  const SharePodVideo({
    required this.controller,
    required this.rect,
    super.key,
  });

  /// The video controller bound to the backend's player.
  final VideoController controller;

  /// The pod rectangle on the stage (used for fit/aspect hints).
  final Rect rect;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(3),
      child: ColoredBox(
        color: Colors.black,
        child: Video(
          controller: controller,
          width: rect.width,
          height: rect.height,
        ),
      ),
    );
  }
}
