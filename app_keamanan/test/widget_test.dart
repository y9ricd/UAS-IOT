import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:app_keamanan/models/command_record.dart';
import 'package:app_keamanan/models/detection_event.dart';
import 'package:app_keamanan/models/system_status.dart';
import 'package:app_keamanan/screens/command_screen.dart';
import 'package:app_keamanan/screens/history_screen.dart';
import 'package:app_keamanan/screens/home_screen.dart';
import 'package:app_keamanan/screens/live_camera_screen.dart';
import 'package:app_keamanan/screens/login_screen.dart';
import 'package:app_keamanan/services/iot_command_service.dart';

void main() {
  test('SystemStatus mendeteksi online vs offline berdasar heartbeat 70 detik', () {
    final now = DateTime.utc(2026, 12, 11, 8, 0, 0);
    final fresh = SystemStatus.fromMap({
      'python_online': true,
      'esp32_online': true,
      'rssi': -55,
      'uptime_ms': 65000,
      'video_mode': 'MJPEG Port 81',
      'pir': true,
      'orang_terdeteksi': true,
      'jumlah_orang': 1,
      'flash': false,
      'flash_mode': 'auto',
      'mode_deteksi': 'PIR+YOLO',
      'sistem_aktif': true,
      'otomatis_aktif': true,
      'jadwal': '22:00-06:00',
      'status_oto_ket': 'Aktif (Jadwal 22:00-06:00)',
      'last_heartbeat_ms':
          now.subtract(const Duration(seconds: 25)).millisecondsSinceEpoch,
    });
    expect(fresh.isSystemOnline(now), isTrue);

    final stale = SystemStatus.fromMap({
      'python_online': true,
      'last_heartbeat_ms':
          now.subtract(const Duration(seconds: 80)).millisecondsSinceEpoch,
    });
    expect(stale.isSystemOnline(now), isFalse);
  });

  test('IotCommandService.parseRawInput memisahkan command dan argumen', () {
    final c1 = IotCommandService.parseRawInput('/jadwal 22:00-06:00');
    expect(c1.command, '/jadwal');
    expect(c1.arg, '22:00-06:00');

    final c2 = IotCommandService.parseRawInput('status');
    expect(c2.command, '/status');
    expect(c2.arg, '');

    final c3 = IotCommandService.parseRawInput('  /RIWAYAT   10 ');
    expect(c3.command, '/riwayat');
    expect(c3.arg, '10');
  });

  testWidgets('LoginScreen memvalidasi input dan memanggil onSignIn', (tester) async {
    String? capturedEmail;
    String? capturedPass;

    await tester.pumpWidget(
      MaterialApp(
        home: LoginScreen(
          onSignIn: (email, pass) async {
            capturedEmail = email;
            capturedPass = pass;
          },
        ),
      ),
    );

    await tester.tap(find.text('Masuk'));
    await tester.pump();
    expect(find.text('Email wajib diisi.'), findsOneWidget);
    expect(find.text('Kata sandi wajib diisi.'), findsOneWidget);

    await tester.enterText(find.byType(TextFormField).at(0), 'pemilik@contoh.com');
    await tester.enterText(find.byType(TextFormField).at(1), 'rahasia123');
    await tester.tap(find.text('Masuk'));
    await tester.pumpAndSettle();

    expect(capturedEmail, 'pemilik@contoh.com');
    expect(capturedPass, 'rahasia123');
  });

  testWidgets('HomeScreen menampilkan status sistem online/offline dan sensor', (tester) async {
    final now = DateTime.utc(2026, 12, 11, 8, 0, 0);
    final status = SystemStatus.fromMap({
      'python_online': true,
      'esp32_online': true,
      'rssi': -61,
      'uptime_ms': 125000,
      'video_mode': 'MJPEG Port 81',
      'pir': true,
      'orang_terdeteksi': true,
      'jumlah_orang': 2,
      'flash': true,
      'flash_mode': 'on',
      'mode_deteksi': 'PIR+YOLO',
      'sistem_aktif': true,
      'otomatis_aktif': true,
      'jadwal': null,
      'status_oto_ket': 'Aktif (24 jam)',
      'last_heartbeat_ms':
          now.subtract(const Duration(seconds: 10)).millisecondsSinceEpoch,
    });

    await tester.pumpWidget(
      MaterialApp(
        home: HomeScreen(
          userEmail: 'pemilik@contoh.com',
          nowProvider: () => now,
          statusStream: Stream.value(status),
          commandsStream: Stream.value(const <CommandRecord>[]),
          eventsStream: Stream.value(const <DetectionEvent>[]),
          latestPhotoStream: Stream.value(null),
        ),
      ),
    );
    await tester.pump();

    expect(find.text('Sistem ONLINE'), findsOneWidget);
    expect(find.text('ESP32 Online'), findsOneWidget);
    expect(find.text('GERAK TERDETEKSI'), findsOneWidget);
    expect(find.text('ADA (2 orang)'), findsOneWidget);
    expect(find.text('PIR+YOLO'), findsOneWidget);

    await tester.scrollUntilVisible(
      find.text('Pemantauan Otomatis: AKTIF'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Pemantauan Otomatis: AKTIF'), findsOneWidget);
  });

  testWidgets('CommandScreen menampilkan 12 tombol perintah seperti Telegram dan mengirim perintah', (tester) async {
    final sent = <(String, String)>[];
    final records = [
      CommandRecord.fromMap('cmd1', {
        'command': '/buzzer',
        'arg': '',
        'status': 'success',
        'result_message': 'Berhasil: buzzer bunyi 3 kali di ESP32 (100ms/100ms).',
        'created_at_ms': 1765440000000,
      }),
    ];

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: CommandScreen(
            commandsStream: Stream.value(records),
            systemOnline: true,
            status: SystemStatus.fromMap({'esp32_online': true}),
            onSendCommand: (cmd, arg) async {
              sent.add((cmd, arg));
            },
          ),
        ),
      ),
    );
    await tester.pump();

    // Pastikan seluruh 12 tombol Telegram tampil
    for (final row in IotCommandService.telegramKeyboardRows) {
      for (final cmd in row) {
        expect(find.text(cmd), findsWidgets);
      }
    }

    // Pastikan respon IoT tampil di gelembung chat
    expect(
      find.text('Berhasil: buzzer bunyi 3 kali di ESP32 (100ms/100ms).'),
      findsOneWidget,
    );

    // Tekan tombol /foto
    await tester.tap(find.text('/foto'));
    await tester.pumpAndSettle();
    expect(sent, contains(('/foto', '')));

    // Ketik perintah berargumen /jadwal 22:00-06:00
    await tester.enterText(find.byType(TextField), '/jadwal 22:00-06:00');
    await tester.tap(find.byIcon(Icons.send_rounded));
    await tester.pumpAndSettle();
    expect(sent, contains(('/jadwal', '22:00-06:00')));
  });

  testWidgets('HistoryScreen menampilkan kejadian dan tombol Alarm palsu', (tester) async {
    final sent = <(String, String)>[];
    final events = [
      DetectionEvent.fromMap('112', {
        'event_id': 112,
        'timestamp': '2026-12-11 16:18:30',
        'date_str': '2026-12-11',
        'person_count': 1,
        'max_confidence': 0.90,
        'avg_confidence': 0.90,
        'mode': 'PIR+YOLO',
        'logical_ids': [11],
        'false_alarm': false,
        'created_at_ms': 1765444710000,
      }),
    ];

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: HistoryScreen(
            eventsStream: Stream.value(events),
            onSendCommand: (cmd, arg) async {
              sent.add((cmd, arg));
            },
          ),
        ),
      ),
    );
    await tester.pump();

    expect(find.text('PERINGATAN (ID #112): Terdeteksi 1 orang'), findsOneWidget);
    expect(find.text('ID Orang: #11'), findsOneWidget);

    await tester.tap(find.text('Alarm palsu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Ya, Alarm Palsu'));
    await tester.pumpAndSettle();

    expect(sent, [('/false_alarm', '112')]);
  });

  testWidgets('LiveCameraScreen memuat URL live dari SystemStatus dan tombol kontrol bekerja', (tester) async {
    Uri? requestedUri;
    String? requestedToken;
    final sent = <(String, String)>[];

    final status = SystemStatus.fromMap({
      'python_online': true,
      'esp32_online': true,
      'pir': false,
      'jumlah_orang': 0,
      'live_url': 'https://contoh.trycloudflare.com/api/live/frame',
      'live_token': 'tok_rahasia_123',
      'last_heartbeat_ms': DateTime.now().millisecondsSinceEpoch,
    });

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: LiveCameraScreen(
            status: status,
            systemOnline: true,
            frameFetcher: (uri, token) async {
              requestedUri = uri;
              requestedToken = token;
              return null;
            },
            onSendCommand: (cmd, arg) async {
              sent.add((cmd, arg));
            },
          ),
        ),
      ),
    );
    await tester.pump();

    expect(requestedUri, isNotNull);
    expect(requestedUri!.host, 'contoh.trycloudflare.com');
    expect(requestedUri!.queryParameters['annotated'], '1');
    expect(requestedToken, 'tok_rahasia_123');

    await tester.drag(find.byType(ListView), const Offset(0, -250));
    await tester.pump();

    await tester.tap(find.text('Jeda'));
    await tester.pump();
    expect(find.text('DIJEDA'), findsOneWidget);

    await tester.drag(find.byType(ListView), const Offset(0, -250));
    await tester.pump();

    await tester.tap(find.text('/buzzer'));
    await tester.pump();
    expect(sent, [('/buzzer', '')]);
  });
}
