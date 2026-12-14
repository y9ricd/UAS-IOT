import 'dart:convert';
import 'dart:typed_data';

/// Model foto manual terbaru dari dokumen Firestore `sistem/foto_terbaru`.
class LatestPhoto {
  const LatestPhoto({
    required this.thumbnailBase64,
    required this.capturedAt,
    required this.umurFrameS,
    required this.flashDipakai,
    required this.createdAtMs,
  });

  final String thumbnailBase64;
  final String capturedAt;
  final double umurFrameS;
  final bool flashDipakai;
  final int createdAtMs;

  factory LatestPhoto.fromMap(Map<String, dynamic> map) {
    return LatestPhoto(
      thumbnailBase64: (map['thumbnail_base64'] ?? '').toString(),
      capturedAt: (map['captured_at'] ?? '-').toString(),
      umurFrameS: _toDouble(map['umur_frame_s']),
      flashDipakai: map['flash_dipakai'] == true,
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

  Uint8List? decodePhotoBytes() {
    if (thumbnailBase64.isEmpty) return null;
    try {
      return base64Decode(thumbnailBase64);
    } catch (_) {
      return null;
    }
  }
}
