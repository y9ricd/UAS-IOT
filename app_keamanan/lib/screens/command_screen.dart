import 'package:flutter/material.dart';

import '../models/command_record.dart';
import '../models/system_status.dart';
import '../services/iot_command_service.dart';
import '../widgets/photo_viewer.dart';

/// Halaman Perintah IoT dengan antarmuka mirip chat bot Telegram + keyboard 12 tombol.
class CommandScreen extends StatefulWidget {
  const CommandScreen({
    super.key,
    required this.commandsStream,
    required this.onSendCommand,
    this.status,
    this.systemOnline = false,
  });

  final Stream<List<CommandRecord>> commandsStream;
  final SendCommandCallback onSendCommand;
  final SystemStatus? status;
  final bool systemOnline;

  @override
  State<CommandScreen> createState() => _CommandScreenState();
}

class _CommandScreenState extends State<CommandScreen> {
  final TextEditingController _inputController = TextEditingController();
  bool _showKeyboard = true;
  bool _sending = false;

  @override
  void dispose() {
    _inputController.dispose();
    super.dispose();
  }

  Future<void> _dispatchRaw(String rawText) async {
    final parsed = IotCommandService.parseRawInput(rawText);
    if (parsed.command.isEmpty || _sending) return;

    setState(() => _sending = true);
    try {
      await widget.onSendCommand(parsed.command, parsed.arg);
      if (!mounted) return;
      _inputController.clear();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Gagal mengirim perintah: $e')),
      );
    } finally {
      if (mounted) {
        setState(() => _sending = false);
      }
    }
  }

  Future<void> _openScheduleDialog() async {
    final startCtrl = TextEditingController(text: '22:00');
    final endCtrl = TextEditingController(text: '06:00');
    final currentJadwal = widget.status?.jadwal;
    if (currentJadwal != null && currentJadwal.contains('-')) {
      final parts = currentJadwal.split('-');
      if (parts.length == 2) {
        startCtrl.text = parts[0].trim();
        endCtrl.text = parts[1].trim();
      }
    }

    final result = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Atur Jadwal Pemantauan'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Format 24 jam (HH:MM). Mendukung jadwal melewati tengah malam, contoh 22:00 sampai 06:00.',
              style: TextStyle(fontSize: 13),
            ),
            const SizedBox(height: 14),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: startCtrl,
                    decoration: const InputDecoration(
                      labelText: 'Mulai',
                      hintText: '22:00',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 8),
                  child: Text('-'),
                ),
                Expanded(
                  child: TextField(
                    controller: endCtrl,
                    decoration: const InputDecoration(
                      labelText: 'Selesai',
                      hintText: '06:00',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop('off'),
            child: const Text('Hapus Jadwal (24 Jam)'),
          ),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(),
            child: const Text('Batal'),
          ),
          FilledButton(
            onPressed: () {
              final s = startCtrl.text.trim();
              final e = endCtrl.text.trim();
              Navigator.of(ctx).pop('$s-$e');
            },
            child: const Text('Simpan'),
          ),
        ],
      ),
    );

    startCtrl.dispose();
    endCtrl.dispose();

    if (result != null && result.isNotEmpty) {
      await _dispatchRaw('/jadwal $result');
    }
  }

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;
    final espOnline = widget.status?.esp32Online ?? false;

    return Column(
      children: [
        _IotStatusStrip(
          systemOnline: widget.systemOnline,
          espOnline: espOnline,
        ),
        Expanded(
          child: StreamBuilder<List<CommandRecord>>(
            stream: widget.commandsStream,
            builder: (context, snapshot) {
              if (snapshot.hasError) {
                return Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Text(
                      'Gagal memuat log perintah:\n${snapshot.error}',
                      textAlign: TextAlign.center,
                    ),
                  ),
                );
              }
              if (snapshot.connectionState == ConnectionState.waiting &&
                  !snapshot.hasData) {
                return const Center(child: CircularProgressIndicator());
              }

              final commands = snapshot.data ?? const <CommandRecord>[];
              if (commands.isEmpty) {
                return Center(
                  child: Padding(
                    padding: const EdgeInsets.all(28),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          Icons.smart_toy_outlined,
                          size: 54,
                          color: colorScheme.primary,
                        ),
                        const SizedBox(height: 12),
                        const Text(
                          'Bot Kontrol IoT Siap',
                          style: TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          'Tekan salah satu tombol perintah di bawah (seperti /foto, /status, /buzzer) atau ketik /jadwal 22:00-06:00. Alat IoT Anda akan langsung merespon.',
                          textAlign: TextAlign.center,
                          style: TextStyle(color: colorScheme.onSurfaceVariant),
                        ),
                      ],
                    ),
                  ),
                );
              }

              return ListView.builder(
                reverse: true,
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                itemCount: commands.length,
                itemBuilder: (context, index) {
                  final rec = commands[index];
                  return _CommandExchangeTile(record: rec);
                },
              );
            },
          ),
        ),
        Container(
          decoration: BoxDecoration(
            color: colorScheme.surfaceContainerLowest,
            border: Border(
              top: BorderSide(color: colorScheme.outlineVariant),
            ),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(8, 6, 8, 6),
                child: Row(
                  children: [
                    IconButton(
                      tooltip: _showKeyboard
                          ? 'Sembunyikan Tombol Perintah'
                          : 'Tampilkan Tombol Perintah',
                      onPressed: () =>
                          setState(() => _showKeyboard = !_showKeyboard),
                      icon: Icon(
                        _showKeyboard ? Icons.keyboard_hide : Icons.grid_view,
                        color: colorScheme.primary,
                      ),
                    ),
                    IconButton(
                      tooltip: 'Atur /jadwal',
                      onPressed: _sending ? null : _openScheduleDialog,
                      icon: const Icon(Icons.schedule),
                    ),
                    Expanded(
                      child: TextField(
                        controller: _inputController,
                        textInputAction: TextInputAction.send,
                        onSubmitted: _dispatchRaw,
                        decoration: InputDecoration(
                          hintText: 'Pesan / perintah (mis. /jadwal 22:00-06:00)',
                          isDense: true,
                          contentPadding: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 10,
                          ),
                          filled: true,
                          fillColor: colorScheme.surfaceContainerHighest
                              .withValues(alpha: 0.55),
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(24),
                            borderSide: BorderSide.none,
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                    IconButton.filled(
                      tooltip: 'Kirim Perintah',
                      onPressed: _sending
                          ? null
                          : () => _dispatchRaw(_inputController.text),
                      icon: _sending
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.white,
                              ),
                            )
                          : const Icon(Icons.send_rounded),
                    ),
                  ],
                ),
              ),
              if (_showKeyboard)
                _TelegramCommandKeyboard(
                  disabled: _sending,
                  onPressed: _dispatchRaw,
                ),
            ],
          ),
        ),
      ],
    );
  }
}

class _IotStatusStrip extends StatelessWidget {
  const _IotStatusStrip({
    required this.systemOnline,
    required this.espOnline,
  });

  final bool systemOnline;
  final bool espOnline;

  @override
  Widget build(BuildContext context) {
    final ready = systemOnline && espOnline;
    final bgColor = ready
        ? Colors.green.shade50
        : (systemOnline ? Colors.orange.shade50 : Colors.red.shade50);
    final fgColor = ready
        ? Colors.green.shade900
        : (systemOnline ? Colors.orange.shade900 : Colors.red.shade900);

    final message = ready
        ? 'Python & ESP32 ONLINE — siap merespon perintah secara langsung'
        : systemOnline
            ? 'Python ONLINE, tetapi ESP32 Offline — perintah hardware (/foto, /flash, /buzzer) mungkin gagal'
            : 'Python OFFLINE — perintah akan kedaluwarsa (> 30 dtk) sampai monitor_yolo_pir.py aktif';

    return Container(
      width: double.infinity,
      color: bgColor,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      child: Row(
        children: [
          Icon(
            ready
                ? Icons.check_circle
                : (systemOnline ? Icons.warning_amber : Icons.cloud_off),
            size: 16,
            color: fgColor,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              message,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: fgColor,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _CommandExchangeTile extends StatelessWidget {
  const _CommandExchangeTile({required this.record});

  final CommandRecord record;

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;
    final photoBytes = record.decodePhotoBytes();

    Color badgeColor;
    IconData badgeIcon;
    String statusLabel;

    if (record.isWaiting) {
      badgeColor = Colors.blue.shade700;
      badgeIcon = Icons.hourglass_top;
      statusLabel =
          record.status == 'processing' ? 'Diproses IoT...' : 'Menunggu IoT...';
    } else if (record.isSuccess) {
      badgeColor = Colors.green.shade700;
      badgeIcon = Icons.check_circle;
      statusLabel = 'Berhasil';
    } else if (record.isExpired) {
      badgeColor = Colors.orange.shade800;
      badgeIcon = Icons.timer_off;
      statusLabel = 'Kedaluwarsa';
    } else {
      badgeColor = Colors.red.shade700;
      badgeIcon = Icons.error_outline;
      statusLabel = 'Gagal';
    }

    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Bubble permintaan pengguna (kanan, mirip Telegram)
          Align(
            alignment: Alignment.centerRight,
            child: Container(
              constraints: const BoxConstraints(maxWidth: 290),
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
              decoration: BoxDecoration(
                color: colorScheme.primary,
                borderRadius: const BorderRadius.only(
                  topLeft: Radius.circular(16),
                  topRight: Radius.circular(16),
                  bottomLeft: Radius.circular(16),
                  bottomRight: Radius.circular(4),
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    record.fullCommandText,
                    style: TextStyle(
                      color: colorScheme.onPrimary,
                      fontWeight: FontWeight.w600,
                      fontSize: 14,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    record.formattedTime,
                    style: TextStyle(
                      color: colorScheme.onPrimary.withValues(alpha: 0.78),
                      fontSize: 10,
                    ),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 6),
          // Bubble respon IoT / Bot (kiri, mirip Telegram)
          Align(
            alignment: Alignment.centerLeft,
            child: Container(
              constraints: const BoxConstraints(maxWidth: 330),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: colorScheme.surfaceContainerHigh,
                borderRadius: const BorderRadius.only(
                  topLeft: Radius.circular(4),
                  topRight: Radius.circular(16),
                  bottomLeft: Radius.circular(16),
                  bottomRight: Radius.circular(16),
                ),
                border: Border.all(
                  color: badgeColor.withValues(alpha: 0.25),
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(badgeIcon, size: 15, color: badgeColor),
                      const SizedBox(width: 5),
                      Text(
                        'DETEKSI IoT • $statusLabel',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                          color: badgeColor,
                        ),
                      ),
                    ],
                  ),
                  if (photoBytes != null) ...[
                    const SizedBox(height: 8),
                    GestureDetector(
                      onTap: () => showFullScreenPhoto(
                        context,
                        bytes: photoBytes,
                        title: 'Foto Manual (${record.command})',
                        subtitle: record.formattedTime,
                      ),
                      child: ClipRRect(
                        borderRadius: BorderRadius.circular(10),
                        child: Image.memory(
                          photoBytes,
                          fit: BoxFit.cover,
                          width: double.infinity,
                          gaplessPlayback: true,
                        ),
                      ),
                    ),
                  ],
                  const SizedBox(height: 8),
                  if (record.isWaiting)
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        SizedBox(
                          width: 14,
                          height: 14,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: badgeColor,
                          ),
                        ),
                        const SizedBox(width: 8),
                        const Flexible(
                          child: Text(
                            'Mengirim ke Python & ESP32-CAM...',
                            style: TextStyle(fontSize: 13),
                          ),
                        ),
                      ],
                    )
                  else
                    SelectableText(
                      record.resultMessage.isNotEmpty
                          ? record.resultMessage
                          : 'Perintah selesai tanpa pesan tambahan.',
                      style: const TextStyle(fontSize: 13, height: 1.35),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _TelegramCommandKeyboard extends StatelessWidget {
  const _TelegramCommandKeyboard({
    required this.disabled,
    required this.onPressed,
  });

  final bool disabled;
  final ValueChanged<String> onPressed;

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;

    return Container(
      color: colorScheme.surfaceContainerLow,
      padding: const EdgeInsets.fromLTRB(8, 4, 8, 8),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: IotCommandService.telegramKeyboardRows.map((row) {
          return Padding(
            padding: const EdgeInsets.symmetric(vertical: 3),
            child: Row(
              children: row.map((cmd) {
                return Expanded(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 3),
                    child: FilledButton.tonal(
                      onPressed: disabled ? null : () => onPressed(cmd),
                      style: FilledButton.styleFrom(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 4,
                          vertical: 10,
                        ),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(10),
                        ),
                        textStyle: const TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      child: Text(
                        cmd,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ),
                );
              }).toList(growable: false),
            ),
          );
        }).toList(growable: false),
      ),
    );
  }
}
