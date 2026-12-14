import 'dart:convert';
import 'dart:typed_data';

/// Model satu dokumen perintah kontrol pada koleksi Firestore `perintah_kontrol`.
class CommandRecord {
  const CommandRecord({
    required this.id,
    required this.command,
    required this.arg,
    required this.status,
    required this.resultMessage,
    required this.createdAtMs,
    this.processedAtMs,
    this.thumbnailBase64,
    this.createdBy,
  });

  final String id;
  final String command;
  final String arg;
  final String status; // pending | processing | success | failed | expired
  final String resultMessage;
  final int createdAtMs;
  final int? processedAtMs;
  final String? thumbnailBase64;
  final String? createdBy;

  factory CommandRecord.fromMap(String id, Map<String, dynamic> map) {
    return CommandRecord(
      id: id,
      command: (map['command'] ?? '').toString(),
      arg: (map['arg'] ?? '').toString(),
      status: (map['status'] ?? 'pending').toString(),
      resultMessage: (map['result_message'] ?? '').toString(),
      createdAtMs: _toInt(map['created_at_ms']),
      processedAtMs: map['processed_at_ms'] != null
          ? _toInt(map['processed_at_ms'])
          : null,
      thumbnailBase64: map['thumbnail_base64']?.toString(),
      createdBy: map['created_by']?.toString(),
    );
  }

  static int _toInt(dynamic value) {
    if (value is int) return value;
    if (value is num) return value.toInt();
    return int.tryParse(value?.toString() ?? '') ?? 0;
  }

  String get fullCommandText => arg.isEmpty ? command : '$command $arg';

  bool get isWaiting => status == 'pending' || status == 'processing';
  bool get isSuccess => status == 'success';
  bool get isExpired => status == 'expired';
  bool get isFailed => status == 'failed';

  Uint8List? decodePhotoBytes() {
    final b64 = thumbnailBase64;
    if (b64 == null || b64.isEmpty) return null;
    try {
      return base64Decode(b64);
    } catch (_) {
      return null;
    }
  }

  String get formattedTime {
    if (createdAtMs <= 0) return '--:--';
    final dt = DateTime.fromMillisecondsSinceEpoch(createdAtMs).toLocal();
    final hh = dt.hour.toString().padLeft(2, '0');
    final mm = dt.minute.toString().padLeft(2, '0');
    final ss = dt.second.toString().padLeft(2, '0');
    return '$hh:$mm:$ss';
  }
}
