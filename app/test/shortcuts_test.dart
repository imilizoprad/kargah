import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kargah/player/shortcuts.dart';

/// Unit tests for the pure key→action shortcut mapping (DESIGN.md §4 Slice 5).
void main() {
  group('keyToAction — plain keys', () {
    test('space and k toggle play', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.space,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.togglePlay,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyK,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.togglePlay,
      );
    });

    test('arrows and j/l seek', () {
      for (final key in [
        LogicalKeyboardKey.arrowLeft,
        LogicalKeyboardKey.keyJ,
      ]) {
        expect(
          keyToAction(key: key, isMetaOrCtrl: false, isShift: false),
          PlayerAction.seekBackward,
        );
      }
      for (final key in [
        LogicalKeyboardKey.arrowRight,
        LogicalKeyboardKey.keyL,
      ]) {
        expect(
          keyToAction(key: key, isMetaOrCtrl: false, isShift: false),
          PlayerAction.seekForward,
        );
      }
    });

    test('home/end jump', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.home,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.goToStart,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.end,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.goToEnd,
      );
    });

    test('panel toggles c/p/b', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyC,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.toggleChat,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyP,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.togglePeople,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyB,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.toggleBoard,
      );
    });

    test('m mutes, s screenshots, / and ? show help', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyM,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.toggleMute,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyS,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.screenshot,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.slash,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        PlayerAction.showHelp,
      );
      // '?' = shift+slash
      expect(
        keyToAction(
          key: LogicalKeyboardKey.slash,
          isMetaOrCtrl: false,
          isShift: true,
        ),
        PlayerAction.showHelp,
      );
    });

    test('an unmapped key returns null', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyZ,
          isMetaOrCtrl: false,
          isShift: false,
        ),
        isNull,
      );
    });
  });

  group('keyToAction — chords', () {
    test('shift+arrows change speed', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.arrowRight,
          isMetaOrCtrl: false,
          isShift: true,
        ),
        PlayerAction.speedUp,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.arrowLeft,
          isMetaOrCtrl: false,
          isShift: true,
        ),
        PlayerAction.speedDown,
      );
    });

    test('ctrl/cmd chords: f fullscreen, m mute, / help', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyF,
          isMetaOrCtrl: true,
          isShift: false,
        ),
        PlayerAction.toggleFullscreen,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyM,
          isMetaOrCtrl: true,
          isShift: false,
        ),
        PlayerAction.toggleMute,
      );
      expect(
        keyToAction(
          key: LogicalKeyboardKey.slash,
          isMetaOrCtrl: true,
          isShift: false,
        ),
        PlayerAction.showHelp,
      );
    });

    test('an unmapped chord returns null', () {
      expect(
        keyToAction(
          key: LogicalKeyboardKey.keyZ,
          isMetaOrCtrl: true,
          isShift: false,
        ),
        isNull,
      );
    });
  });

  group('actionLabel', () {
    test('every action has a non-empty label', () {
      for (final action in PlayerAction.values) {
        expect(actionLabel(action), isNotEmpty);
      }
    });
  });
}
