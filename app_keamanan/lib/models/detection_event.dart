import 'dart:convert';
import 'dart:typed_data';

/// Model satu kejadian deteksi orang dari koleksi Firestore `riwayat_kejadian`.
class DetectionEvent {
  const DetectionEvent({
    required this.id,
    required this.eventId,
    required this.timestamp,
    required this.dateStr,
    required this.personCount,
    required this.maxConfidence,
    required this.avgConfidence,
    required this.mode,
    required this.logicalIds,
    required this.falseAlarm,
    required this.createdAtMs,
    this.falseAlarmAt,
    this.thumbnailBase64,
  });

  final String id;
  final int eventId;
  final String timestamp;
  final String dateStr;
  final int personCount;
  final double maxConfidence;
  final double avgConfidence;
  final String mode;
  final List<int> logicalIds;
  final bool falseAlarm;
  final int createdAtMs;
  final String? falseAlarmAt;
  final String? thumbnailBase64;

  factory DetectionEvent.fromMap(String id, Map<String, dynamic> map) {
    final rawIds = map['logical_ids'];
    final ids = <int>[];
    if (rawIds is List) {
      for (final item in rawIds) {
        final parsed = _toInt(item);
        if (parsed > 0) ids.add(parsed);
      }
    }

    return DetectionEvent(
      id: id,
      eventId: _toInt(map['event_id'] ?? id),
      timestamp: (map['timestamp'] ?? '-').toString(),
      dateStr: (map['date_str'] ?? '').toString(),
      personCount: _toInt(map['person_count']),
      maxConfidence: _toDouble(map['max_confidence']),
      avgConfidence: _toDouble(map['avg_confidence']),
      mode: (map['mode'] ?? 'PIR+YOLO').toString(),
      logicalIds: ids,
      falseAlarm: map['false_alarm'] == true,
      falseAlarmAt: map['false_alarm_at']?.toString(),
      thumbnailBase64: map['thumbnail_base64']?.toString(),
      createdAtMs: _toInt(map['created_at_ms']),
    );
  }

  static int _toInt(dynamic value) {
    if (value is int) return value;
    if (value is num) return value.toInt();
    return int.tryParse(value?.toString() ?? '') ?? 0;
  }

  static double _toDouble(dynamic value) {
    if (value is double) return value;
    if (value is num) return value.toDouble();
    return double.tryParse(value?.toString() ?? '') ?? 0.0;
  }

  String get formattedLogicalIds {
    if (logicalIds.isEmpty) return '-';
    return logicalIds.map((e) => '#$e').join(', ');
  }

  String get confidencePercentText => '${(maxConfidence * 100).round()}%';

  Uint8List? decodePhotoBytes() {
    final b64 = thumbnailBase64;
    if (b64 == null || b64.isEmpty) return null;
    try {
      return base64Decode(b64);
    } catch (_) {
      return null;
    }
  }
}
