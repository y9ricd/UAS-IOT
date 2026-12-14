import 'package:flutter/material.dart';

import '../models/detection_event.dart';
import '../services/iot_command_service.dart';
import '../widgets/photo_viewer.dart';

/// Halaman Riwayat Deteksi real-time dari Firestore `riwayat_kejadian` + tombol Alarm palsu.
class HistoryScreen extends StatefulWidget {
  const HistoryScreen({
    super.key,
    required this.eventsStream,
    required this.onSendCommand,
  });

  final Stream<List<DetectionEvent>> eventsStream;
  final SendCommandCallback onSendCommand;

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  final Set<int> _markingIds = <int>{};

  Future<void> _markFalseAlarm(DetectionEvent event) async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Tandai Alarm Palsu?'),
        content: Text(
          'Kejadian ID #${event.eventId} (${event.timestamp}) akan ditandai sebagai alarm palsu dan foto aslinya disimpan untuk evaluasi.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Batal'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Ya, Alarm Palsu'),
          ),
        ],
      ),
    );
    if (confirm != true) return;

    setState(() => _markingIds.add(event.eventId));
    try {
      await widget.onSendCommand('/false_alarm', event.eventId.toString());
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            'Permintaan alarm palsu untuk ID #${event.eventId} dikirim ke IoT.',
          ),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Gagal mengirim alarm palsu: $e')),
      );
    } finally {
      if (mounted) {
        setState(() => _markingIds.remove(event.eventId));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return StreamBuilder<List<DetectionEvent>>(
      stream: widget.eventsStream,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Text(
                'Gagal memuat riwayat deteksi:\n${snapshot.error}',
                textAlign: TextAlign.center,
              ),
            ),
          );
        }
        if (snapshot.connectionState == ConnectionState.waiting &&
            !snapshot.hasData) {
          return const Center(child: CircularProgressIndicator());
        }

        final events = snapshot.data ?? const <DetectionEvent>[];
        if (events.isEmpty) {
          return const Center(
            child: Padding(
              padding: EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.history, size: 52, color: Colors.grey),
                  SizedBox(height: 12),
                  Text(
                    'Belum ada riwayat deteksi',
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
                  ),
                  SizedBox(height: 6),
                  Text(
                    'Saat ESP32-CAM + YOLOv8 mendeteksi orang valid, foto & detailnya akan muncul di sini.',
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
            ),
          );
        }

        final validTotal = events.where((e) => !e.falseAlarm).length;
        final falseTotal = events.where((e) => e.falseAlarm).length;

        return ListView.builder(
          padding: const EdgeInsets.all(14),
          itemCount: events.length + 1,
          itemBuilder: (context, index) {
            if (index == 0) {
              return Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Card(
                  elevation: 0,
                  color: Theme.of(context).colorScheme.secondaryContainer,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 14,
                      vertical: 12,
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceAround,
                      children: [
                        _SummaryPill(label: 'Total', value: '${events.length}'),
                        _SummaryPill(label: 'Valid', value: '$validTotal'),
                        _SummaryPill(
                          label: 'Alarm Palsu',
                          value: '$falseTotal',
                        ),
                      ],
                    ),
                  ),
                ),
              );
            }

            final ev = events[index - 1];
            return _EventAlertCard(
              event: ev,
              isSending: _markingIds.contains(ev.eventId),
              onMarkFalseAlarm: () => _markFalseAlarm(ev),
            );
          },
        );
      },
    );
  }
}

class _SummaryPill extends StatelessWidget {
  const _SummaryPill({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          value,
          style: Theme.of(context).textTheme.titleLarge?.copyWith(
                fontWeight: FontWeight.bold,
              ),
        ),
        Text(
          label,
          style: Theme.of(context).textTheme.labelSmall,
        ),
      ],
    );
  }
}

class _EventAlertCard extends StatelessWidget {
  const _EventAlertCard({
    required this.event,
    required this.isSending,
    required this.onMarkFalseAlarm,
  });

  final DetectionEvent event;
  final bool isSending;
  final VoidCallback onMarkFalseAlarm;

  @override
  Widget build(BuildContext context) {
    final photoBytes = event.decodePhotoBytes();
    final colorScheme = Theme.of(context).colorScheme;

    return Card(
      margin: const EdgeInsets.only(bottom: 14),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (photoBytes != null)
            GestureDetector(
              onTap: () => showFullScreenPhoto(
                context,
                bytes: photoBytes,
                title: 'Peringatan ID #${event.eventId}',
                subtitle: event.timestamp,
              ),
              child: AspectRatio(
                aspectRatio: 4 / 3,
                child: Image.memory(
                  photoBytes,
                  fit: BoxFit.cover,
                  gaplessPlayback: true,
                ),
              ),
            ),
          Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'PERINGATAN (ID #${event.eventId}): Terdeteksi ${event.personCount} orang',
                        style: const TextStyle(
                          fontWeight: FontWeight.bold,
                          fontSize: 15,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Chip(
                      label: Text(
                        event.falseAlarm ? 'ALARM PALSU' : 'VALID',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                      backgroundColor: event.falseAlarm
                          ? Colors.orange.shade800
                          : Colors.red.shade700,
                      visualDensity: VisualDensity.compact,
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text('ID Orang: ${event.formattedLogicalIds}'),
                Text('Waktu: ${event.timestamp}'),
                Text('Confidence: maks ${event.confidencePercentText}'),
                Text('Mode: ${event.mode}'),
                if (event.falseAlarm && event.falseAlarmAt != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    'Ditandai alarm palsu pada: ${event.falseAlarmAt}',
                    style: TextStyle(
                      fontSize: 12,
                      color: colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  child: OutlinedButton.icon(
                    onPressed:
                        (event.falseAlarm || isSending) ? null : onMarkFalseAlarm,
                    icon: isSending
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Icon(
                            event.falseAlarm
                                ? Icons.check_circle_outline
                                : Icons.flag_outlined,
                          ),
                    label: Text(
                      event.falseAlarm
                          ? 'Sudah ditandai: Alarm palsu'
                          : 'Alarm palsu',
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
