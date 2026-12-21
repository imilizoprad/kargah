/// Keyboard shortcuts for the Kargah player (DESIGN.md §4 Slice 5, §8): the
/// desktop control surface. Pure key→action mapping, unit-testable; the widget
/// layer (KeyboardShortcuts wiring in home_screen) just feeds it events.
///
/// Mirrors the old project's player shortcuts (space, ←/→, J/L/K, F, M, C, ?)
/// adapted to a Flutter [LogicalKeyboardKey] / [KeyEvent] model.
library;

import 'package:flutter/services.dart';

/// The discrete actions a shortcut can trigger.
enum PlayerAction {
  /// Toggle play/pause.
  togglePlay,

  /// Seek backward by the default step (10 s).
  seekBackward,

  /// Seek forward by the default step (10 s).
  seekForward,

  /// Jump to the start.
  goToStart,

  /// Jump to the end.
  goToEnd,

  /// Increase playback speed.
  speedUp,

  /// Decrease playback speed.
  speedDown,

  /// Mute / unmute.
  toggleMute,

  /// Enter / exit fullscreen (cinema).
  toggleFullscreen,

  /// Toggle the chat panel.
  toggleChat,

  /// Toggle the people panel.
  togglePeople,

  /// Toggle the board panel.
  toggleBoard,

  /// Show the help / shortcuts overlay.
  showHelp,

  /// Screenshot / frame grab (desktop).
  screenshot,
}

/// Maps a key event to a PlayerAction, or null when it is not a shortcut.
///
/// [isMetaOrCtrl] should be true when Ctrl (Windows/Linux) or Cmd (macOS)
/// is held — used for the few modifier chords. Plain keys (no modifier) map
/// to the core transport shortcuts.
PlayerAction? keyToAction({
  required LogicalKeyboardKey key,
  required bool isMetaOrCtrl,
  required bool isShift,
}) {
  // Modifier chords first (so e.g. Ctrl+F is fullscreen, not nothing).
  if (isMetaOrCtrl) {
    switch (key) {
      case LogicalKeyboardKey.keyF:
        return PlayerAction.toggleFullscreen;
      case LogicalKeyboardKey.keyM:
        return PlayerAction.toggleMute;
      case LogicalKeyboardKey.slash:
        return PlayerAction.showHelp;
      default:
        return null;
    }
  }
  // Shift chords.
  if (isShift) {
    switch (key) {
      case LogicalKeyboardKey.slash: // '?' on US layouts
        return PlayerAction.showHelp;
      case LogicalKeyboardKey.arrowRight:
        return PlayerAction.speedUp;
      case LogicalKeyboardKey.arrowLeft:
        return PlayerAction.speedDown;
      case LogicalKeyboardKey.keyN:
        return PlayerAction.goToEnd;
      case LogicalKeyboardKey.keyP:
        return PlayerAction.goToStart;
      default:
        return null;
    }
  }
  // Plain keys.
  switch (key) {
    case LogicalKeyboardKey.space:
      return PlayerAction.togglePlay;
    case LogicalKeyboardKey.arrowLeft:
    case LogicalKeyboardKey.keyJ:
      return PlayerAction.seekBackward;
    case LogicalKeyboardKey.arrowRight:
    case LogicalKeyboardKey.keyL:
      return PlayerAction.seekForward;
    case LogicalKeyboardKey.keyK:
      return PlayerAction.togglePlay;
    case LogicalKeyboardKey.home:
      return PlayerAction.goToStart;
    case LogicalKeyboardKey.end:
      return PlayerAction.goToEnd;
    case LogicalKeyboardKey.keyM:
      return PlayerAction.toggleMute;
    case LogicalKeyboardKey.keyC:
      return PlayerAction.toggleChat;
    case LogicalKeyboardKey.keyP:
      return PlayerAction.togglePeople;
    case LogicalKeyboardKey.keyB:
      return PlayerAction.toggleBoard;
    case LogicalKeyboardKey.keyS:
      return PlayerAction.screenshot;
    case LogicalKeyboardKey.slash:
      return PlayerAction.showHelp;
    default:
      return null;
  }
}

/// A short human label for [action] (used in the help overlay + tooltips).
String actionLabel(PlayerAction action) {
  switch (action) {
    case PlayerAction.togglePlay:
      return 'Play / Pause';
    case PlayerAction.seekBackward:
      return 'Seek back 10s';
    case PlayerAction.seekForward:
      return 'Seek forward 10s';
    case PlayerAction.goToStart:
      return 'Go to start';
    case PlayerAction.goToEnd:
      return 'Go to end';
    case PlayerAction.speedUp:
      return 'Faster';
    case PlayerAction.speedDown:
      return 'Slower';
    case PlayerAction.toggleMute:
      return 'Mute';
    case PlayerAction.toggleFullscreen:
      return 'Fullscreen';
    case PlayerAction.toggleChat:
      return 'Toggle chat';
    case PlayerAction.togglePeople:
      return 'Toggle people';
    case PlayerAction.toggleBoard:
      return 'Toggle board';
    case PlayerAction.showHelp:
      return 'Shortcuts help';
    case PlayerAction.screenshot:
      return 'Screenshot';
  }
}
