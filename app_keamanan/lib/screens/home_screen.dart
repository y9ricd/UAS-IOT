import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';

import '../models/command_record.dart';
import '../models/detection_event.dart';
import '../models/latest_photo.dart';
import '../models/system_status.dart';
import '../services/iot_command_service.dart';
import '../widgets/photo_viewer.dart';
import 'command_screen.dart';
import 'history_screen.dart';
import 'live_camera_screen.dart';

/// Halaman utama dengan 3 tab: Beranda (Status + Aksi Cepat), Perintah (seperti Telegram), dan Riwayat.
class HomeScreen extends StatefulWidget {
  const HomeScreen({
    super.key,
    this.statusStream,
    this.commandsStream,
    this.eventsStream,
    this.latestPhotoStream,
    this.onSendCommand,
    this.userEmail,
    this.onSignOut,
    this.nowProvider,
  });

  final Stream<SystemStatus?>? statusStream;
  final Stream<List<CommandRecord>>? commandsStream;
  final Stream<List<DetectionEvent>>? eventsStream;
  final Stream<LatestPhoto?>? latestPhotoStream;
  final SendCommandCallback? onSendCommand;
  final String? userEmail;
  final Future<void> Function()? onSignOut;
  final DateTime Function()? nowProvider;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  Timer? _heartbeatTimer;
  int _selectedTab = 0;

  late final IotCommandService _service;
  late final Stream<SystemStatus?> _statusStream;
  late final Stream<List<CommandRecord>> _commandsStream;
  late final Stream<List<DetectionEvent>> _eventsStream;
  late final Stream<LatestPhoto?> _latestPhotoStream;

  @override
  void initState() {
    super.initState();
    _service = IotCommandService();
    final hasFirebase = Firebase.apps.isNotEmpty;

    _statusStream = widget.statusStream ??
        (hasFirebase ? _service.watchStatus() : const Stream.empty());
    _commandsStream = widget.commandsStream ??
        (hasFirebase ? _service.watchCommands() : const Stream.empty());
    _eventsStream = widget.eventsStream ??
        (hasFirebase ? _service.watchEvents() : const Stream.empty());
    _latestPhotoStream = widget.latestPhotoStream ??
        (hasFirebase ? _service.watchLatestPhoto() : const Stream.empty());

    // Perbarui tampilan setiap 5 detik agar status berubah ke OFFLINE jika heartbeat > 70s.
    _heartbeatTimer = Timer.periodic(const Duration(seconds: 5), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _heartbeatTimer?.cancel();
    super.dispose();
  }

  DateTime _now() => widget.nowProvider?.call() ?? DateTime.now();

  String? _resolveEmail() {
    if (widget.userEmail != null) return widget.userEmail;
    if (Firebase.apps.isNotEmpty) {
      return FirebaseAuth.instance.currentUser?.email;
    }
    return null;
  }

  Future<void> _sendCommand(String command, String arg) async {
    if (widget.onSendCommand != null) {
      await widget.onSendCommand!(command, arg);
      return;
    }
    await _service.sendCommand(
      command,
      arg: arg,
      createdBy: _resolveEmail(),
    );
  }

  Future<void> _sendQuickCommand(String command) async {
    try {
      await _sendCommand(command, '');
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Perintah $command dikirim ke IoT...'),
          action: SnackBarAction(
            label: 'Lihat Respon',
            onPressed: () {
              if (mounted) setState(() => _selectedTab = 2);
            },
          ),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Gagal mengirim $command: $e')),
      );
    }
  }

  Future<void> _handleSignOut() async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Keluar dari Akun'),
        content: const Text('Apakah Anda yakin ingin keluar dari aplikasi?'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Batal'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Keluar'),
          ),
        ],
      ),
    );
    if (confirm != true) return;
    if (widget.onSignOut != null) {
      await widget.onSignOut!();
    } else {
      await FirebaseAuth.instance.signOut();
    }
  }

  String get _appBarTitle {
    switch (_selectedTab) {
      case 1:
        return 'Live Kamera';
      case 2:
        return 'Perintah IoT (Bot)';
      case 3:
        return 'Riwayat Deteksi';
      default:
        return 'Beranda Keamanan';
    }
  }

  @override
  Widget build(BuildContext context) {
    final email = _resolveEmail();

    return StreamBuilder<SystemStatus?>(
      stream: _statusStream,
      builder: (context, snapshot) {
        final status = snapshot.data;
        final now = _now();
        final systemOnline = status?.isSystemOnline(now) ?? false;

        Widget body;
        if (_selectedTab == 1) {
          body = LiveCameraScreen(
            onSendCommand: _sendCommand,
            status: status,
            systemOnline: systemOnline,
          );
        } else if (_selectedTab == 2) {
          body = CommandScreen(
            commandsStream: _commandsStream,
            onSendCommand: _sendCommand,
            status: status,
            systemOnline: systemOnline,
          );
        } else if (_selectedTab == 3) {
          body = HistoryScreen(
            eventsStream: _eventsStream,
            onSendCommand: _sendCommand,
          );
        } else {
          body = _buildDashboardBody(
            context,
            snapshot: snapshot,
            status: status,
            now: now,
            systemOnline: systemOnline,
            email: email,
          );
        }

        return Scaffold(
          appBar: AppBar(
            title: Text(_appBarTitle),
            actions: [
              IconButton(
                tooltip: 'Keluar',
                onPressed: _handleSignOut,
                icon: const Icon(Icons.logout),
              ),
            ],
          ),
          body: body,
          bottomNavigationBar: NavigationBar(
            selectedIndex: _selectedTab,
            onDestinationSelected: (idx) => setState(() => _selectedTab = idx),
            destinations: const [
              NavigationDestination(
                icon: Icon(Icons.dashboard_outlined),
                selectedIcon: Icon(Icons.dashboard),
                label: 'Beranda',
              ),
              NavigationDestination(
                icon: Icon(Icons.videocam_outlined),
                selectedIcon: Icon(Icons.videocam),
                label: 'Live',
              ),
              NavigationDestination(
                icon: Icon(Icons.terminal_outlined),
                selectedIcon: Icon(Icons.terminal),
                label: 'Perintah',
              ),
              NavigationDestination(
                icon: Icon(Icons.history_outlined),
                selectedIcon: Icon(Icons.history),
                label: 'Riwayat',
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildDashboardBody(
    BuildContext context, {
    required AsyncSnapshot<SystemStatus?> snapshot,
    required SystemStatus? status,
    required DateTime now,
    required bool systemOnline,
    required String? email,
  }) {
    if (snapshot.hasError) {
      return _ErrorView(error: snapshot.error.toString());
    }
    if (snapshot.connectionState == ConnectionState.waiting &&
        !snapshot.hasData) {
      return const Center(child: CircularProgressIndicator());
    }
    if (status == null) {
      return _EmptyStatusView(email: email);
    }

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (email != null && email.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: Text(
              'Akun: $email',
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
            ),
          ),
        _ConnectionBanner(
          systemOnline: systemOnline,
          esp32Online: status.esp32Online,
          heartbeatAgeText: status.formatHeartbeatAge(now),
          rssi: status.rssi,
          uptimeText: status.formattedUptime,
          videoMode: status.videoMode,
        ),
        const SizedBox(height: 16),
        Text(
          'Status Sensor & Sistem',
          style: Theme.of(context).textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.bold,
              ),
        ),
        const SizedBox(height: 10),
        GridView.count(
          crossAxisCount: 2,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          crossAxisSpacing: 12,
          mainAxisSpacing: 12,
          childAspectRatio: 1.35,
          children: [
            _StatusTile(
              icon: Icons.sensors,
              title: 'Sensor PIR',
              value: status.pir ? 'GERAK TERDETEKSI' : 'Tidak Ada Gerakan',
              active: status.pir,
              activeColor: Colors.orange,
            ),
            _StatusTile(
              icon: Icons.person_search,
              title: 'Deteksi Orang',
              value: status.orangTerdeteksi
                  ? 'ADA (${status.jumlahOrang} orang)'
                  : 'Tidak Ada Orang',
              active: status.orangTerdeteksi,
              activeColor: Colors.red,
            ),
            _StatusTile(
              icon: status.flash ? Icons.flash_on : Icons.flash_off,
              title: 'LED Flash',
              value: '${status.flash ? "ON" : "OFF"}\n${status.flashModeLabel}',
              active: status.flash,
              activeColor: Colors.amber.shade700,
            ),
            _StatusTile(
              icon: Icons.tune,
              title: 'Mode Deteksi',
              value: status.modeDeteksi,
              active: true,
              activeColor: Colors.indigo,
            ),
          ],
        ),
        const SizedBox(height: 12),
        Card(
          child: ListTile(
            leading: Icon(
              status.otomatisAktif
                  ? Icons.verified_user
                  : Icons.pause_circle_outline,
              color: status.otomatisAktif ? Colors.green : Colors.grey,
            ),
            title: Text(
              status.otomatisAktif
                  ? 'Pemantauan Otomatis: AKTIF'
                  : 'Pemantauan Otomatis: NONAKTIF',
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              'Jadwal: ${status.jadwal ?? "24 jam"}\n${status.statusOtoKet}',
            ),
            isThreeLine: true,
          ),
        ),
        const SizedBox(height: 16),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(
              'Kontrol Cepat IoT',
              style: Theme.of(context).textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.bold,
                  ),
            ),
            TextButton.icon(
              onPressed: () => setState(() => _selectedTab = 2),
              icon: const Icon(Icons.terminal, size: 18),
              label: const Text('Buka Bot Perintah'),
            ),
          ],
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/foto'),
              icon: const Icon(Icons.camera_alt_outlined, size: 18),
              label: const Text('/foto'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/buzzer'),
              icon: const Icon(Icons.notifications_active_outlined, size: 18),
              label: const Text('/buzzer'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand(
                status.sistemAktif ? '/nonaktif' : '/aktif',
              ),
              icon: Icon(
                status.sistemAktif
                    ? Icons.pause_circle_outline
                    : Icons.play_circle_outline,
                size: 18,
              ),
              label: Text(status.sistemAktif ? '/nonaktif' : '/aktif'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/mode'),
              icon: const Icon(Icons.swap_horiz, size: 18),
              label: const Text('/mode'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/flash_on'),
              icon: const Icon(Icons.flash_on, size: 18),
              label: const Text('/flash_on'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/flash_off'),
              icon: const Icon(Icons.flash_off, size: 18),
              label: const Text('/flash_off'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickCommand('/flash_auto'),
              icon: const Icon(Icons.flash_auto, size: 18),
              label: const Text('/flash_auto'),
            ),
          ],
        ),
        const SizedBox(height: 16),
        StreamBuilder<LatestPhoto?>(
          stream: _latestPhotoStream,
          builder: (context, photoSnap) {
            final photo = photoSnap.data;
            final bytes = photo?.decodePhotoBytes();
            if (photo == null || bytes == null) {
              return const SizedBox.shrink();
            }
            return Card(
              clipBehavior: Clip.antiAlias,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ListTile(
                    leading: const Icon(Icons.photo_camera_back),
                    title: const Text(
                      'Foto Manual Terbaru (/foto)',
                      style: TextStyle(fontWeight: FontWeight.w600),
                    ),
                    subtitle: Text(
                      '${photo.capturedAt} • Flash: ${photo.flashDipakai ? "Ya" : "Tidak"}',
                    ),
                  ),
                  GestureDetector(
                    onTap: () => showFullScreenPhoto(
                      context,
                      bytes: bytes,
                      title: 'Foto Manual Terbaru',
                      subtitle: photo.capturedAt,
                    ),
                    child: AspectRatio(
                      aspectRatio: 4 / 3,
                      child: Image.memory(
                        bytes,
                        fit: BoxFit.cover,
                        gaplessPlayback: true,
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        ),
      ],
    );
  }
}

class _ConnectionBanner extends StatelessWidget {
  const _ConnectionBanner({
    required this.systemOnline,
    required this.esp32Online,
    required this.heartbeatAgeText,
    required this.rssi,
    required this.uptimeText,
    required this.videoMode,
  });

  final bool systemOnline;
  final bool esp32Online;
  final String heartbeatAgeText;
  final int rssi;
  final String uptimeText;
  final String videoMode;

  @override
  Widget build(BuildContext context) {
    final bgColor = systemOnline ? Colors.green.shade50 : Colors.red.shade50;
    final fgColor = systemOnline ? Colors.green.shade900 : Colors.red.shade900;
    final badgeColor =
        systemOnline ? Colors.green.shade700 : Colors.red.shade700;

    return Card(
      color: bgColor,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: badgeColor.withValues(alpha: 0.35)),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  systemOnline ? Icons.cloud_done : Icons.cloud_off,
                  color: badgeColor,
                  size: 28,
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    systemOnline ? 'Sistem ONLINE' : 'Sistem OFFLINE',
                    style: Theme.of(context).textTheme.titleLarge?.copyWith(
                          fontWeight: FontWeight.bold,
                          color: fgColor,
                        ),
                  ),
                ),
                Chip(
                  label: Text(
                    esp32Online ? 'ESP32 Online' : 'ESP32 Offline',
                    style: const TextStyle(color: Colors.white, fontSize: 12),
                  ),
                  backgroundColor: esp32Online
                      ? Colors.green.shade700
                      : Colors.red.shade700,
                  visualDensity: VisualDensity.compact,
                ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              'Tanda hidup terakhir: $heartbeatAgeText',
              style: TextStyle(color: fgColor),
            ),
            const SizedBox(height: 4),
            Text(
              'WiFi ESP32: $rssi dBm  •  Uptime: $uptimeText  •  $videoMode',
              style: TextStyle(
                color: fgColor.withValues(alpha: 0.85),
                fontSize: 13,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _StatusTile extends StatelessWidget {
  const _StatusTile({
    required this.icon,
    required this.title,
    required this.value,
    required this.active,
    required this.activeColor,
  });

  final IconData icon;
  final String title;
  final String value;
  final bool active;
  final Color activeColor;

  @override
  Widget build(BuildContext context) {
    final color = active ? activeColor : Theme.of(context).colorScheme.outline;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Row(
              children: [
                Icon(icon, color: color, size: 22),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    title,
                    style: Theme.of(context).textTheme.labelLarge,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              ],
            ),
            Text(
              value,
              style: Theme.of(context).textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.bold,
                    color: active ? color : null,
                  ),
            ),
          ],
        ),
      ),
    );
  }
}

class _EmptyStatusView extends StatelessWidget {
  const _EmptyStatusView({this.email});

  final String? email;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.hourglass_empty, size: 48, color: Colors.grey),
            const SizedBox(height: 12),
            const Text(
              'Belum ada data status dari Python.',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 8),
            Text(
              'Pastikan monitor_yolo_pir.py sedang berjalan dan terhubung ke Firestore.'
              '${email != null ? '\nAkun aktif: $email' : ''}',
              textAlign: TextAlign.center,
            ),
          ],
        ),
      ),
    );
  }
}

class _ErrorView extends StatelessWidget {
  const _ErrorView({required this.error});

  final String error;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.error_outline, size: 48, color: Colors.red),
            const SizedBox(height: 12),
            const Text(
              'Gagal membaca status Firestore',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            Text(
              error,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 13),
            ),
          ],
        ),
      ),
    );
  }
}
