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

import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:kargah/parser/amf0.dart';
import 'package:kargah/parser/archive.dart';
import 'package:kargah/parser/scene_builder.dart';
import 'package:kargah/parser/session.dart';
import 'package:kargah/player/session_clock.dart';
import 'package:kargah/ui/room_stage.dart';
import 'package:material_ui/material_ui.dart';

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

  @override
  void dispose() {
    _clock?.dispose();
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
    final clock = SessionClock(session)..addListener(_onClockTick);

    if (!mounted) return;
    setState(() {
      _session = session;
      _clock = clock;
      _archiveName = file.uri.pathSegments.last;
      _busy = false;
      _statusMessage = opened.errors.isEmpty
          ? null
          : 'Opened with ${opened.errors.length} warning(s): '
              '${opened.errors.first.error}';
    });
  }

  void _onClockTick() {
    if (mounted) setState(() {});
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
      body: _buildBody(context, session, clock),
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
    return Column(
      children: [
        if (_statusMessage != null)
          Material(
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
          ),
        Expanded(
          child: RoomStage(
            session: session,
            positionMs: clock.positionMs,
            onPodTap: (pod) {
              final label = pod.podName ?? pod.podType ?? pod.podKey;
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(content: Text('Pod: $label')),
              );
            },
          ),
        ),
      ],
    );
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
