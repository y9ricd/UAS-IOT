import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../models/system_status.dart';
import '../services/iot_command_service.dart';
import '../widgets/photo_viewer.dart';

typedef LiveFrameFetcher = Future<Uint8List?> Function(Uri uri, String? token);

/// Halaman Live Kamera: menampilkan umpan kamera real-time (dengan/tanpa kotak YOLO)
/// langsung dari Cloud Server (otomatis via Firestore `live_url`) atau URL manual ESP32.
class LiveCameraScreen extends StatefulWidget {
  const LiveCameraScreen({
    super.key,
    required this.onSendCommand,
    this.status,
    this.systemOnline = false,
    this.frameFetcher,
  });

  final SendCommandCallback onSendCommand;
  final SystemStatus? status;
  final bool systemOnline;
  final LiveFrameFetcher? frameFetcher;

  @override
  State<LiveCameraScreen> createState() => _LiveCameraScreenState();
}

class _LiveCameraScreenState extends State<LiveCameraScreen> {
  Timer? _nextFetchTimer;
  HttpClient? _httpClient;
  bool _isPlaying = true;
  bool _showYoloOverlay = true;
  bool _fetching = false;
  bool _disposed = false;
  String? _customUrl;

  Uint8List? _currentBytes;
  DateTime? _lastFrameAt;
  String? _errorText;
  int _frameCount = 0;

  @override
  void initState() {
    super.initState();
    _httpClient = HttpClient()
      ..connectionTimeout = const Duration(seconds: 4)
      ..idleTimeout = const Duration(seconds: 15);
    _scheduleNextFetch(Duration.zero);
  }

  @override
  void didUpdateWidget(covariant LiveCameraScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.status?.liveUrl != widget.status?.liveUrl &&
        _isPlaying &&
        _currentBytes == null) {
      _scheduleNextFetch(Duration.zero);
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _nextFetchTimer?.cancel();
    _httpClient?.close(force: true);
    super.dispose();
  }

  String? get _effectiveBaseUrl {
    final custom = _customUrl?.trim();
    if (custom != null && custom.isNotEmpty) return custom;
    final fromCloud = widget.status?.liveUrl?.trim();
    if (fromCloud != null && fromCloud.isNotEmpty) return fromCloud;
    return null;
  }

  String? get _effectiveToken {
    if (_customUrl != null && _customUrl!.trim().isNotEmpty) return null;
    return widget.status?.liveToken;
  }

  void _scheduleNextFetch(Duration delay) {
    if (_disposed || !_isPlaying) return;
    _nextFetchTimer?.cancel();
    if (delay == Duration.zero) {
      _fetchOnce();
    } else {
      _nextFetchTimer = Timer(delay, () {
        if (!_disposed && _isPlaying) {
          _fetchOnce();
        }
      });
    }
  }

  Uri? _buildRequestUri() {
    final raw = _effectiveBaseUrl;
    if (raw == null || raw.isEmpty) return null;
    final parsed = Uri.tryParse(raw);
    if (parsed == null || !parsed.hasScheme) return null;

    final isCloudLive = parsed.path.contains('/api/live/frame');
    final params = Map<String, String>.from(parsed.queryParameters);
    if (isCloudLive) {
      params['annotated'] = _showYoloOverlay ? '1' : '0';
    }
    params['_t'] = DateTime.now().millisecondsSinceEpoch.toString();
    return parsed.replace(queryParameters: params);
  }

  Future<Uint8List?> _defaultFetchFrame(Uri uri, String? token) async {
    final client = _httpClient;
    if (client == null) return null;
    final req = await client.getUrl(uri).timeout(const Duration(seconds: 4));
    req.headers.set(HttpHeaders.connectionHeader, 'keep-alive');
    if (token != null && token.isNotEmpty) {
      req.headers.set('X-Live-Token', token);
    }
    final resp = await req.close().timeout(const Duration(seconds: 5));
    if (resp.statusCode != 200) {
      await resp.drain<void>();
      throw HttpException('HTTP ${resp.statusCode}');
    }
    final chunks = BytesBuilder(copy: false);
    await for (final part in resp) {
      chunks.add(part);
    }
    final bytes = chunks.takeBytes();
    return bytes.isEmpty ? null : bytes;
  }

  Future<void> _fetchOnce() async {
    if (_fetching || _disposed || !mounted) return;
    final uri = _buildRequestUri();
    if (uri == null) {
      _scheduleNextFetch(const Duration(milliseconds: 800));
      return;
    }

    _fetching = true;
    var hadError = false;
    try {
      final fetcher = widget.frameFetcher ?? _defaultFetchFrame;
      final bytes = await fetcher(uri, _effectiveToken);
      if (_disposed || !mounted) return;
      if (bytes != null && bytes.isNotEmpty) {
        setState(() {
          _currentBytes = bytes;
          _lastFrameAt = DateTime.now();
          _frameCount++;
          _errorText = null;
        });
      }
    } catch (e) {
      hadError = true;
      if (_disposed || !mounted) return;
      setState(() {
        _errorText = 'Menunggu frame kamera ($e)';
      });
    } finally {
      _fetching = false;
      if (!_disposed && mounted && _isPlaying) {
        _scheduleNextFetch(
          Duration(milliseconds: hadError ? 500 : 30),
        );
      }
    }
  }

  Future<void> _openUrlDialog() async {
    final ctrl = TextEditingController(text: _customUrl ?? '');
    final result = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Sumber URL Live Kamera'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Biarkan kosong untuk memakai URL otomatis dari Cloud Server (Google Colab / VPS).\n\n'
              'Atau isi URL snapshot lokal ESP32 jika di WiFi yang sama, contoh:\n'
              'http://192.168.1.100/capture',
              style: TextStyle(fontSize: 13),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: ctrl,
              keyboardType: TextInputType.url,
              decoration: const InputDecoration(
                labelText: 'URL Manual (opsional)',
                hintText: 'http://192.168.1.100/capture',
                border: OutlineInputBorder(),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(''),
            child: const Text('Pakai Otomatis'),
          ),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(),
            child: const Text('Batal'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(ctrl.text.trim()),
            child: const Text('Simpan'),
          ),
        ],
      ),
    );
    ctrl.dispose();

    if (result != null && mounted) {
      setState(() {
        _customUrl = result.isEmpty ? null : result;
        _errorText = null;
      });
      if (_isPlaying) {
        _fetchOnce();
      }
    }
  }

  Future<void> _sendQuickControl(String cmd) async {
    try {
      await widget.onSendCommand(cmd, '');
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Perintah $cmd dikirim ke ESP32-CAM...'),
          duration: const Duration(seconds: 2),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Gagal mengirim $cmd: $e')),
      );
    }
  }

  String _formatLastTime() {
    final t = _lastFrameAt;
    if (t == null) return 'Belum ada frame';
    final hh = t.hour.toString().padLeft(2, '0');
    final mm = t.minute.toString().padLeft(2, '0');
    final ss = t.second.toString().padLeft(2, '0');
    return 'Update $hh:$mm:$ss';
  }

  @override
  Widget build(BuildContext context) {
    final hasUrl = _effectiveBaseUrl != null;
    final status = widget.status;
    final colorScheme = Theme.of(context).colorScheme;

    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          clipBehavior: Clip.antiAlias,
          elevation: 1,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              AspectRatio(
                aspectRatio: 4 / 3,
                child: Container(
                  color: Colors.black,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      if (_currentBytes != null)
                        Image.memory(
                          _currentBytes!,
                          fit: BoxFit.contain,
                          gaplessPlayback: true,
                        )
                      else
                        Center(
                          child: Padding(
                            padding: const EdgeInsets.all(20),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(
                                  hasUrl
                                      ? Icons.videocam_outlined
                                      : Icons.videocam_off_outlined,
                                  size: 48,
                                  color: Colors.white54,
                                ),
                                const SizedBox(height: 10),
                                Text(
                                  hasUrl
                                      ? (_errorText ??
                                          'Menghubungkan ke live kamera ESP32-CAM...')
                                      : 'URL Live Kamera belum tersedia.\nJalankan Cloud Server (Colab/VPS) atau ketuk tombol URL untuk isi alamat ESP32 lokal.',
                                  textAlign: TextAlign.center,
                                  style: const TextStyle(
                                    color: Colors.white70,
                                    fontSize: 13,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      // Badge status LIVE di kiri atas
                      Positioned(
                        top: 10,
                        left: 10,
                        child: Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 10,
                            vertical: 4,
                          ),
                          decoration: BoxDecoration(
                            color: Colors.black.withValues(alpha: 0.65),
                            borderRadius: BorderRadius.circular(20),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Container(
                                width: 8,
                                height: 8,
                                decoration: BoxDecoration(
                                  shape: BoxShape.circle,
                                  color: !_isPlaying
                                      ? Colors.grey
                                      : (_currentBytes != null &&
                                              _errorText == null)
                                          ? Colors.redAccent
                                          : Colors.amber,
                                ),
                              ),
                              const SizedBox(width: 6),
                              Text(
                                !_isPlaying
                                    ? 'DIJEDA'
                                    : (_currentBytes != null &&
                                            _errorText == null)
                                        ? 'LIVE'
                                        : 'MENUNGGU',
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontSize: 11,
                                  fontWeight: FontWeight.bold,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      // Tombol layar penuh di kanan atas
                      if (_currentBytes != null)
                        Positioned(
                          top: 6,
                          right: 6,
                          child: IconButton(
                            tooltip: 'Layar Penuh',
                            style: IconButton.styleFrom(
                              backgroundColor:
                                  Colors.black.withValues(alpha: 0.55),
                              foregroundColor: Colors.white,
                            ),
                            onPressed: () => showFullScreenPhoto(
                              context,
                              bytes: _currentBytes!,
                              title: 'Live Kamera ESP32-CAM',
                              subtitle: _formatLastTime(),
                            ),
                            icon: const Icon(Icons.fullscreen),
                          ),
                        ),
                      // Bar info bawah
                      Positioned(
                        left: 0,
                        right: 0,
                        bottom: 0,
                        child: Container(
                          color: Colors.black.withValues(alpha: 0.55),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 6,
                          ),
                          child: Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              Text(
                                '${_formatLastTime()} • #$_frameCount',
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontSize: 11,
                                ),
                              ),
                              Text(
                                status == null
                                    ? 'Status: -'
                                    : 'PIR: ${status.pir ? "GERAK" : "Aman"} • Orang: ${status.jumlahOrang}',
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontSize: 11,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                child: Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    FilledButton.icon(
                      onPressed: () {
                        setState(() => _isPlaying = !_isPlaying);
                        if (_isPlaying) {
                          _scheduleNextFetch(Duration.zero);
                        } else {
                          _nextFetchTimer?.cancel();
                        }
                      },
                      icon: Icon(_isPlaying ? Icons.pause : Icons.play_arrow),
                      label: Text(_isPlaying ? 'Jeda' : 'Putar Live'),
                    ),
                    FilterChip(
                      selected: _showYoloOverlay,
                      label: const Text('Kotak YOLO'),
                      onSelected: (val) {
                        setState(() => _showYoloOverlay = val);
                        if (_isPlaying) _fetchOnce();
                      },
                    ),
                    OutlinedButton.icon(
                      onPressed: _openUrlDialog,
                      icon: const Icon(Icons.link, size: 18),
                      label: Text(_customUrl != null ? 'URL Manual' : 'URL'),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (_errorText != null && _currentBytes != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Text(
              _errorText!,
              style: TextStyle(fontSize: 12, color: colorScheme.error),
            ),
          ),
        Text(
          'Kontrol Langsung Saat Live',
          style: Theme.of(context).textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.bold,
              ),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/foto'),
              icon: const Icon(Icons.camera_alt_outlined, size: 18),
              label: const Text('/foto'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/flash_on'),
              icon: const Icon(Icons.flash_on, size: 18),
              label: const Text('/flash_on'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/flash_off'),
              icon: const Icon(Icons.flash_off, size: 18),
              label: const Text('/flash_off'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/flash_auto'),
              icon: const Icon(Icons.flash_auto, size: 18),
              label: const Text('/flash_auto'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/buzzer'),
              icon: const Icon(Icons.notifications_active_outlined, size: 18),
              label: const Text('/buzzer'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _sendQuickControl('/mode'),
              icon: const Icon(Icons.swap_horiz, size: 18),
              label: const Text('/mode'),
            ),
          ],
        ),
      ],
    );
  }
}
