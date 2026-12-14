import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';

import '../models/command_record.dart';
import '../models/detection_event.dart';
import '../models/latest_photo.dart';
import '../models/system_status.dart';

typedef SendCommandCallback = Future<void> Function(String command, String arg);

/// Layanan komunikasi real-time antara aplikasi Flutter dan Python/ESP32 via Firestore.
class IotCommandService {
  IotCommandService({
    this.firestore,
    this.auth,
  });

  final FirebaseFirestore? firestore;
  final FirebaseAuth? auth;

  FirebaseFirestore get _db => firestore ?? FirebaseFirestore.instance;
  FirebaseAuth get _firebaseAuth => auth ?? FirebaseAuth.instance;

  /// Tata letak keyboard 3x4 persis seperti bot Telegram `DETEKSI`.
  static const List<List<String>> telegramKeyboardRows = [
    ['/foto', '/status', '/riwayat'],
    ['/flash_on', '/flash_off', '/flash_auto'],
    ['/aktif', '/nonaktif', '/rekap'],
    ['/buzzer', '/mode', '/bantuan'],
  ];

  /// Memecah teks mentah (mis. `/jadwal 22:00-06:00`) menjadi `(command, arg)`.
  static ({String command, String arg}) parseRawInput(String rawText) {
    final trimmed = rawText.trim();
    if (trimmed.isEmpty) return (command: '', arg: '');

    final firstSpace = trimmed.indexOf(RegExp(r'\s+'));
    String cmd;
    String arg;
    if (firstSpace == -1) {
      cmd = trimmed.toLowerCase();
      arg = '';
    } else {
      cmd = trimmed.substring(0, firstSpace).toLowerCase();
      arg = trimmed.substring(firstSpace).trim();
    }

    if (!cmd.startsWith('/')) {
      cmd = '/$cmd';
    }
    return (command: cmd, arg: arg);
  }

  Stream<SystemStatus?> watchStatus() {
    return _db
        .collection('sistem')
        .doc('status')
        .snapshots()
        .map((snap) {
      final data = snap.data();
      if (!snap.exists || data == null) return null;
      return SystemStatus.fromMap(data);
    });
  }

  Stream<LatestPhoto?> watchLatestPhoto() {
    return _db
        .collection('sistem')
        .doc('foto_terbaru')
        .snapshots()
        .map((snap) {
      final data = snap.data();
      if (!snap.exists || data == null) return null;
      return LatestPhoto.fromMap(data);
    });
  }

  Stream<List<CommandRecord>> watchCommands({int limit = 40}) {
    return _db
        .collection('perintah_kontrol')
        .orderBy('created_at_ms', descending: true)
        .limit(limit)
        .snapshots()
        .map((snap) {
      return snap.docs
          .map((doc) => CommandRecord.fromMap(doc.id, doc.data()))
          .toList(growable: false);
    });
  }

  Stream<List<DetectionEvent>> watchEvents({int limit = 30}) {
    return _db
        .collection('riwayat_kejadian')
        .orderBy('created_at_ms', descending: true)
        .limit(limit)
        .snapshots()
        .map((snap) {
      return snap.docs
          .map((doc) => DetectionEvent.fromMap(doc.id, doc.data()))
          .toList(growable: false);
    });
  }

  /// Mengirim dokumen perintah baru ke `perintah_kontrol` agar segera dieksekusi Python & ESP32.
  Future<void> sendCommand(
    String command, {
    String arg = '',
    String? createdBy,
  }) async {
    final parsed = parseRawInput(arg.isEmpty ? command : '$command $arg');
    if (parsed.command.isEmpty) return;

    final email = createdBy ?? _firebaseAuth.currentUser?.email ?? '';
    await _db.collection('perintah_kontrol').add({
      'command': parsed.command,
      'arg': parsed.arg,
      'status': 'pending',
      'result_message': '',
      'created_at': FieldValue.serverTimestamp(),
      'created_at_ms': DateTime.now().millisecondsSinceEpoch,
      'created_by': email,
      'source': 'flutter_app',
    });
  }
}
