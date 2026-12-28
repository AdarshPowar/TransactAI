import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../services/api_service.dart';
import '../services/app_api.dart';
import '../services/notification_service.dart';
import '../services/sms_consent.dart';
import '../services/sms_service.dart';

class PrivacyLink extends StatelessWidget {
  const PrivacyLink({super.key});

  @override
  Widget build(BuildContext context) => TextButton.icon(
    icon: const Icon(Icons.privacy_tip_outlined),
    label: const Text('Privacy policy'),
    onPressed: () async {
      final policy = await rootBundle.loadString('assets/privacy.txt');
      if (!context.mounted) return;
      final parts = policy.trim().split(RegExp(r'\r?\n\r?\n'));
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (context) => Scaffold(
            appBar: AppBar(title: const Text('Privacy policy')),
            body: SafeArea(
              child: ListView(
                padding: const EdgeInsets.all(20),
                children: [
                  for (final part in parts)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 16),
                      child: SelectableText(
                        part,
                        style: part.length < 55 && !part.startsWith('Updated')
                            ? Theme.of(context).textTheme.titleLarge
                            : Theme.of(context).textTheme.bodyLarge,
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      );
    },
  );
}

class SmsControls extends StatefulWidget {
  const SmsControls({super.key, this.service, this.requestAccess});
  final ApiService? service;
  final Future<bool> Function()? requestAccess;
  @override
  State<SmsControls> createState() => _SmsControlsState();
}

class _SmsControlsState extends State<SmsControls> {
  bool busy = false;

  void notice(String message) {
    if (mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(message)));
    }
  }

  Future<void> change(bool enable) async {
    if (busy) return;
    setState(() => busy = true);
    final client = widget.service ?? api;
    final generation = client.sessionVersion;
    try {
      if (!enable) {
        await SmsConsent.revoke();
        await NotificationService.instance.clearSession();
        notice('SMS import is off. Saved transactions remain in your account.');
        return;
      }
      final accepted = await showDialog<bool>(
        context: context,
        builder: (dialog) => AlertDialog(
          scrollable: true,
          title: const Text('Allow automatic SMS import?'),
          content: const Text(
            'TransactAI reads recent inbox SMS on this phone, even in the background when the app is closed. '
            'It looks for new bank alerts received after you agree. Android grants access to the inbox, including personal messages.\n\n'
            'To categorize transactions, update your dashboard and avoid duplicates, TransactAI sends the amount, type, '
            'recognized merchant, time and a hashed identifier to its server. Full messages, balances and OTPs stay on this phone.\n\n'
            'You can use Classify manually without permission. Turn import off anytime in Profile or SMS Feed.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialog, false),
              child: const Text('Not now'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialog, true),
              child: const Text('I agree'),
            ),
          ],
        ),
      );
      if (accepted != true || !mounted || generation != client.sessionVersion) {
        return;
      }
      if (!await (widget.requestAccess?.call() ??
          SmsService.hasAccess(request: true))) {
        notice(
          'SMS import stays off. To enable it, allow SMS access in Android settings.',
        );
        return;
      }
      if (!mounted || generation != client.sessionVersion) return;
      final owner = (await client.me())['id'] as String;
      if (!mounted || generation != client.sessionVersion) return;
      await SmsConsent.grant(owner);
      if (generation != client.sessionVersion) {
        await SmsConsent.revoke();
        return;
      }
      notice('SMS import is on for new bank alerts.');
    } catch (_) {
      notice(
        enable
            ? 'Could not enable SMS import. Check your connection and try again.'
            : 'Could not confirm that import is off. Revoke SMS access in Android settings.',
      );
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => ValueListenableBuilder<bool>(
    valueListenable: SmsConsent.enabled,
    builder: (context, enabled, _) => ListTile(
      contentPadding: EdgeInsets.zero,
      title: const Text('SMS import'),
      subtitle: Text(
        enabled ? 'On for new bank alerts' : 'Off · Manual entry available',
      ),
      trailing: OutlinedButton(
        onPressed: busy ? null : () => change(!enabled),
        child: Text(enabled ? 'Turn off' : 'Enable'),
      ),
    ),
  );
}

class DeleteAccountButton extends StatelessWidget {
  const DeleteAccountButton({super.key, required this.onDeleted});
  final VoidCallback onDeleted;

  @override
  Widget build(BuildContext context) => TextButton.icon(
    icon: const Icon(Icons.delete_forever_outlined),
    label: const Text('Delete account'),
    style: TextButton.styleFrom(
      foregroundColor: Theme.of(context).colorScheme.error,
    ),
    onPressed: () async {
      final deleted = await showDialog<bool>(
        context: context,
        barrierDismissible: false,
        builder: (_) => const _DeleteDialog(),
      );
      if (deleted != true || !context.mounted) return;
      Navigator.of(context).popUntil((route) => route.isFirst);
      onDeleted();
    },
  );
}

class _DeleteDialog extends StatefulWidget {
  const _DeleteDialog();
  @override
  State<_DeleteDialog> createState() => _DeleteDialogState();
}

class _DeleteDialogState extends State<_DeleteDialog> {
  final password = TextEditingController();
  final confirmation = TextEditingController();
  bool busy = false;
  String? error;

  @override
  void dispose() {
    password.dispose();
    confirmation.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    if (busy || confirmation.text != 'DELETE' || password.text.isEmpty) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await api.deleteAccount(password.text);
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (!mounted) return;
      password.clear();
      setState(() {
        busy = false;
        error = e is ApiException && e.statusCode == 403
            ? 'Check your current password.'
            : 'Deletion could not be confirmed. Check your connection or contact support.';
      });
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !busy,
    child: AlertDialog(
      scrollable: true,
      title: const Text('Delete your account?'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Text(
            'Permanently remove your profile, transactions, corrections, budgets and sign-in sessions. '
            'This cannot be undone. SMS in your Android inbox will stay on your phone.',
          ),
          const SizedBox(height: 16),
          TextField(
            controller: password,
            obscureText: true,
            autocorrect: false,
            enableSuggestions: false,
            enabled: !busy,
            onChanged: (_) => setState(() {}),
            decoration: const InputDecoration(labelText: 'Current password'),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: confirmation,
            autocorrect: false,
            enabled: !busy,
            onChanged: (_) => setState(() {}),
            decoration: const InputDecoration(
              labelText: 'Type DELETE to confirm',
            ),
          ),
          if (error != null)
            Text(
              error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: busy ? null : () => Navigator.pop(context, false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          style: FilledButton.styleFrom(
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
          onPressed:
              busy || confirmation.text != 'DELETE' || password.text.isEmpty
              ? null
              : submit,
          child: Text(busy ? 'Deleting…' : 'Permanently delete'),
        ),
      ],
    ),
  );
}
