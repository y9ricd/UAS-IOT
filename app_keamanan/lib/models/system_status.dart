/// Model status real-time sistem keamanan dari dokumen Firestore `sistem/status`.
class SystemStatus {
  const SystemStatus({
    required this.pythonOnline,
    required this.esp32Online,
    required this.rssi,
    required this.uptimeMs,
    required this.videoMode,
    required this.pir,
    required this.orangTerdeteksi,
    required this.jumlahOrang,
    required this.flash,
    required this.flashMode,
    required this.modeDeteksi,
    required this.sistemAktif,
    required this.otomatisAktif,
    required this.jadwal,
    required this.statusOtoKet,
    required this.lastHeartbeatMs,
    this.liveUrl,
    this.liveToken,
  });

  final bool pythonOnline;
  final bool esp32Online;
  final int rssi;
  final int uptimeMs;
  final String videoMode;
  final bool pir;
  final bool orangTerdeteksi;
  final int jumlahOrang;
  final bool flash;
  final String flashMode;
  final String modeDeteksi;
  final bool sistemAktif;
  final bool otomatisAktif;
  final String? jadwal;
  final String statusOtoKet;
  final int lastHeartbeatMs;
  final String? liveUrl;
  final String? liveToken;

  factory SystemStatus.fromMap(Map<String, dynamic> map) {
    return SystemStatus(
      pythonOnline: map['python_online'] == true,
      esp32Online: map['esp32_online'] == true,
      rssi: _toInt(map['rssi']),
      uptimeMs: _toInt(map['uptime_ms']),
      videoMode: (map['video_mode'] ?? '-').toString(),
      pir: map['pir'] == true,
      orangTerdeteksi: map['orang_terdeteksi'] == true,
      jumlahOrang: _toInt(map['jumlah_orang']),
      flash: map['flash'] == true,
      flashMode: (map['flash_mode'] ?? 'auto').toString(),
      modeDeteksi: (map['mode_deteksi'] ?? 'PIR+YOLO').toString(),
      sistemAktif: map['sistem_aktif'] != false,
      otomatisAktif: map['otomatis_aktif'] == true,
      jadwal: map['jadwal']?.toString(),
      statusOtoKet: (map['status_oto_ket'] ?? '-').toString(),
      lastHeartbeatMs: _toInt(map['last_heartbeat_ms']),
      liveUrl: map['live_url']?.toString(),
      liveToken: map['live_token']?.toString(),
    );
  }

  static int _toInt(dynamic value) {
    if (value is int) return value;
    if (value is num) return value.toInt();
    return int.tryParse(value?.toString() ?? '') ?? 0;
  }

  /// Sistem dianggap online bila `python_online == true` dan heartbeat <= 70 detik.
  bool isSystemOnline(
    DateTime now, {
    Duration timeout = const Duration(seconds: 70),
  }) {
    if (!pythonOnline || lastHeartbeatMs <= 0) return false;
    final ageMs = now.millisecondsSinceEpoch - lastHeartbeatMs;
    return ageMs <= timeout.inMilliseconds;
  }

  String formatHeartbeatAge(DateTime now) {
    if (lastHeartbeatMs <= 0) return 'Belum ada tanda hidup';
    final diffSec = ((now.millisecondsSinceEpoch - lastHeartbeatMs) / 1000).round();
    if (diffSec < 0) return 'Baru saja';
    if (diffSec < 60) return '$diffSec detik lalu';
    final diffMin = (diffSec / 60).floor();
    if (diffMin < 60) return '$diffMin menit lalu';
    final diffHr = (diffMin / 60).floor();
    return '$diffHr jam lalu';
  }

  String get formattedUptime {
    final totalSec = (uptimeMs / 1000).floor();
    if (totalSec <= 0) return '0 dtk';
    final hours = totalSec ~/ 3600;
    final minutes = (totalSec % 3600) ~/ 60;
    final seconds = totalSec % 60;
    if (hours > 0) return '${hours}j ${minutes}m ${seconds}d';
    if (minutes > 0) return '${minutes}m ${seconds}d';
    return '${seconds}d';
  }

  String get flashModeLabel {
    switch (flashMode) {
      case 'on':
        return 'Manual ON';
      case 'off':
        return 'Manual OFF';
      default:
        return 'Auto (PIR+YOLO)';
    }
  }
}
