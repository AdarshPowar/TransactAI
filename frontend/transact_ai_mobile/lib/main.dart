import 'package:flutter/material.dart';
import 'theme/constants.dart';
import 'screens/dashboard_screen.dart';
import 'screens/insights_screen.dart';
import 'screens/classify_screen.dart';
import 'screens/launch_screen.dart';
import 'screens/login_screen.dart';
import 'screens/signup_screen.dart';
import 'dart:async';
import 'screens/sms_feed_screen.dart';
import 'services/sms_sync.dart';
import 'services/sms_consent.dart';
import 'services/app_api.dart';
import 'models/transaction.dart';
// ignore: unused_import
import 'screens/profile_screen.dart';
import 'services/notification_service.dart';

import 'services/pin_service.dart';
import 'screens/pin_screen.dart';

@pragma('vm:entry-point')
Future<void> smsWorkerMain() => SmsSync.worker();

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await NotificationService.instance.initialize();
  runApp(const TransactAIApp());
}

/// Global key so SnackBars can be shown from anywhere, even before a
/// Scaffold ancestor exists at the calling context's position in the tree.
final GlobalKey<ScaffoldMessengerState> rootScaffoldMessengerKey =
    GlobalKey<ScaffoldMessengerState>();

enum AppStatus { checking, launch, login, signup, locked, authenticated }

class TransactAIApp extends StatefulWidget {
  const TransactAIApp({super.key});

  @override
  State<TransactAIApp> createState() => _TransactAIAppState();
}

class _TransactAIAppState extends State<TransactAIApp> {
  AppStatus _status = AppStatus.checking;
  List<SmsAlert> _smsAlerts = [];
  int _avatarIndex = 0;
  final _dashboardKey = GlobalKey<DashboardScreenState>();
  final _navigation = GlobalKey<NavigatorState>();

  @override
  void initState() {
    super.initState();
    SmsConsent.enabled.addListener(_consentChanged);
    api.onSessionExpired = () {
      unawaited(SmsConsent.revoke());
      unawaited(PinService.clearAccount());
      unawaited(NotificationService.instance.clearSession());
      _showLogin();
    };
    unawaited(SmsSync.attach(_backgroundScan).then((_) => _checkAuthState()));
  }

  @override
  void dispose() {
    SmsConsent.enabled.removeListener(_consentChanged);
    SmsSync.detach();
    api.onSessionExpired = null;
    super.dispose();
  }

  void _consentChanged() {
    if (!mounted) return;
    if (SmsConsent.enabled.value) {
      unawaited(_fetchSms());
    } else {
      setState(() => _smsAlerts = []);
    }
  }

  void _showLogin() {
    if (!mounted) return;
    _navigation.currentState?.popUntil((route) => route.isFirst);
    rootScaffoldMessengerKey.currentState?.clearSnackBars();
    setState(() {
      _status = AppStatus.login;
      _smsAlerts = [];
      _avatarIndex = 0;
    });
  }

  Future<void> _checkAuthState() async {
    try {
      final restored = await api.restore();
      if (!restored) {
        await SmsConsent.revoke();
        await NotificationService.instance.clearSession();
      } else {
        SmsConsent.enabled.value = await SmsConsent.read() != null;
      }
      final locked = restored && await PinService.hasPin();
      if (mounted) {
        setState(() => _status = !restored ? AppStatus.launch
            : locked ? AppStatus.locked : AppStatus.authenticated);
      }
    } catch (_) {
      await NotificationService.instance.clearSession();
      _showLogin();
    }
  }

  Future<void> _openNewSession() async {
    await SmsConsent.revoke();
    await NotificationService.instance.clearSession();
    await PinService.clearPin();
    await PinService.setBiometricEnabled(false);
    if (mounted) setState(() => _status = AppStatus.authenticated);
  }

  Future<void> _fetchSms() async {
    if (_status != AppStatus.authenticated) return;
    await SmsSync.sync(background: false, publish: _publishInbox);
  }

  Future<bool> _backgroundScan() async {
    if (_status == AppStatus.checking) return true;
    if (_status != AppStatus.authenticated && _status != AppStatus.locked) return false;
    return SmsSync.sync(background: true, publish: _publishInbox);
  }

  void _publishInbox(List<SmsAlert> alerts, bool changed) {
    if (!mounted || _status != AppStatus.authenticated) return;
    setState(() => _smsAlerts = alerts);
    if (changed) _dashboardKey.currentState?.refreshData();
  }

  void _markSaved(String alertId) {
    final index = _smsAlerts.indexWhere((s) => s.id == alertId);
    if (index < 0) return;
    setState(() => _smsAlerts[index] = _smsAlerts[index].copyWith(isClassified: true));
    PinService.markClassified(alertId);
  }

  Future<void> _handleLogout() async {
    setState(() => _status = AppStatus.checking);
    try {
      // Invalidate the API session synchronously and clear the tray even
      // if the server is unreachable.
      await Future.wait([api.logout(), SmsConsent.revoke(), PinService.clearAccount(),
                         NotificationService.instance.clearSession()]);
    } catch (_) {
      rootScaffoldMessengerKey.currentState?.showSnackBar(const SnackBar(
        content: Text('Signed out on this device. Server sign-out could not be confirmed.'),
      ));
    } finally {
      _showLogin();
    }
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      navigatorKey: _navigation,
      title: 'TransactAI',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.darkTheme,
      scaffoldMessengerKey: rootScaffoldMessengerKey,
      home: Scaffold(
        body: AnimatedSwitcher(
          duration: const Duration(milliseconds: 300),
          child: _buildCurrentScreen(),
        ),
      ),
    );
  }

  Widget _buildCurrentScreen() {
    switch (_status) {
      case AppStatus.checking:
        return const Scaffold(
          key: ValueKey('checking'),
          backgroundColor: Colors.black,
          body: Center(
            child: CircularProgressIndicator(color: Colors.white),
          ),
        );

      case AppStatus.launch:
        return LaunchScreen(
          key: const ValueKey('launch'),
          onGetStarted: () => setState(() => _status = AppStatus.login),
        );

      case AppStatus.locked:
        return PinScreen(
          key: const ValueKey('locked'),
          mode: PinScreenMode.verify,
          onSuccess: () => setState(() => _status = AppStatus.authenticated),
          onLoginInstead: _handleLogout,
        );

      case AppStatus.login:
        return LoginScreen(
          key: const ValueKey('login'),
          onLogin: (email, password) async {
            await api.login(email, password);
            await _openNewSession();
          },
          onGoToSignup: () => setState(() => _status = AppStatus.signup),
        );

      case AppStatus.signup:
        return SignupScreen(
          key: const ValueKey('signup'),
          onSignup: (name, email, phone, password) async {
            await api.signup(name, email, phone, password);
            await _openNewSession();
          },
          onGoToLogin: () => setState(() => _status = AppStatus.login),
        );

      case AppStatus.authenticated:
        return TransactAIShell(
          key: const ValueKey('shell'),
          dashboardKey: _dashboardKey,
          smsAlerts: _smsAlerts,
          activeAvatarIndex: _avatarIndex,
          onAvatarChanged: (index) => setState(() => _avatarIndex = index),
          onLogout: _handleLogout,
          onFetchSms: _fetchSms,
          onSmsClassified: _markSaved,
        );
    }
  }
}

class TransactAIShell extends StatefulWidget {
  final GlobalKey<DashboardScreenState> dashboardKey;
  final List<SmsAlert> smsAlerts;
  final int activeAvatarIndex;
  final Function(int) onAvatarChanged;
  final VoidCallback onLogout;
  final Future<void> Function() onFetchSms;
  final ValueChanged<String> onSmsClassified;

  const TransactAIShell({
    super.key,
    required this.dashboardKey,
    required this.smsAlerts,
    required this.activeAvatarIndex,
    required this.onAvatarChanged,
    required this.onLogout,
    required this.onFetchSms,
    required this.onSmsClassified,
  });

  @override
  State<TransactAIShell> createState() => _TransactAIShellState();
}

class _TransactAIShellState extends State<TransactAIShell> with WidgetsBindingObserver {
  int _currentIndex = 0;
  SmsAlert? _selectedAlert;
  Timer? _smsTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      widget.onFetchSms();
    });
    WidgetsBinding.instance.addObserver(this);
    _smsTimer = Timer.periodic(const Duration(seconds: 60), (_) {
      if (mounted && WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        widget.onFetchSms();
      }
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _smsTimer?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (mounted && state == AppLifecycleState.resumed) {
      widget.onFetchSms();
      widget.dashboardKey.currentState?.refreshData();
    }
  }

  @override
  void didUpdateWidget(TransactAIShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!SmsConsent.enabled.value) _selectedAlert = null;
  }

  void _handleNewTransaction(Transaction txn) {
    widget.dashboardKey.currentState?.refreshData();
    final selected = _selectedAlert;
    if (selected != null && selected.body.trim() == txn.rawSms?.trim()) {
      widget.onSmsClassified(selected.id);
    }
  }

  void _classifySmsFromFeed(SmsAlert alert) {
    setState(() {
      _selectedAlert = alert;
      _currentIndex = 3;
    });
  }

  @override
  Widget build(BuildContext context) {
    final List<Widget> screens = [
      DashboardScreen(
        key: widget.dashboardKey,
        transactions: const [],
        onUpdateTransaction: (_) {},
        onSync: widget.onFetchSms,
        onLogout: widget.onLogout,
        activeAvatarIndex: widget.activeAvatarIndex,
        onAvatarChanged: widget.onAvatarChanged,
      ),
      InsightsScreen(
        transactions: const [],
      ),
      SmsFeedScreen(
        smsAlerts: widget.smsAlerts,
        onClassifySms: _classifySmsFromFeed,
        onFetchSms: widget.onFetchSms,
      ),
      ClassifyScreen(
        key: ValueKey(_selectedAlert?.id ?? 'classify-default'),
        onAddTransaction: _handleNewTransaction,
        initialText: _selectedAlert?.body,
        eventId: _selectedAlert?.id,
        smsReceivedAt: _selectedAlert?.timestamp,
      ),
    ];

    final pendingSmsCount =
        widget.smsAlerts.where((s) => !s.isClassified).length;

    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, result) {
        if (_currentIndex != 0) {
          setState(() {
            _currentIndex = 0;
            _selectedAlert = null;
          });
        }
        // Already on home — do nothing, don't exit
      },
      child: Scaffold(
      body: SafeArea(
        child: AnimatedSwitcher(
          duration: const Duration(milliseconds: 200),
          child: screens[_currentIndex],
        ),
      ),
      bottomNavigationBar: Container(
        decoration: const BoxDecoration(
          border: Border(
            top: BorderSide(color: AppColors.border, width: 1.0),
          ),
        ),
        child: BottomNavigationBar(
          currentIndex: _currentIndex,
          onTap: (index) => setState(() {
            _currentIndex = index;
            if (index != 3) _selectedAlert = null;
          }),
          items: [
            const BottomNavigationBarItem(
              icon: Icon(Icons.dashboard_outlined),
              activeIcon: Icon(Icons.dashboard),
              label: 'Overview',
            ),
            const BottomNavigationBarItem(
              icon: Icon(Icons.pie_chart_outline),
              activeIcon: Icon(Icons.pie_chart),
              label: 'Insights',
            ),
            BottomNavigationBarItem(
              icon: Stack(children: [
                const Icon(Icons.mail_outline_outlined),
                if (pendingSmsCount > 0)
                  Positioned(
                    right: 0,
                    top: 0,
                    child: Container(
                      padding: const EdgeInsets.all(1),
                      decoration: const BoxDecoration(
                          color: Colors.amber, shape: BoxShape.circle),
                      constraints:
                          const BoxConstraints(minWidth: 8, minHeight: 8),
                    ),
                  ),
              ]),
              activeIcon: const Icon(Icons.mail),
              label: 'SMS Feed',
            ),
            const BottomNavigationBarItem(
              icon: Icon(Icons.psychology_outlined),
              activeIcon: Icon(Icons.psychology),
              label: 'Classify',
            ),
          ],
        ),
      ),
      ), // Scaffold
    ); // PopScope
  }
}
