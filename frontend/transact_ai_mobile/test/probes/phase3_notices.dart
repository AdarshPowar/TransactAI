import 'dart:io';

import 'package:transact_ai_mobile/services/transaction_notice.dart';

void main() {
  void check(
    String kind,
    String category,
    String receiver,
    num amount,
    String title,
    String body,
  ) {
    final actual = transactionNotice({
      'transaction_type': kind,
      'category': category,
      'amount': amount,
      'receiver': receiver,
    });
    if (actual != (title: title, body: body)) {
      throw StateError('Unexpected $kind notification: $actual');
    }
    stdout.writeln('PASS $kind / $category');
  }

  check(
    'income',
    'Salary',
    'You',
    50000,
    'Salary credited',
    '₹50000.00 credited',
  );
  check(
    'income',
    'Food',
    'Unknown',
    12.5,
    'Income received',
    '₹12.50 credited',
  );
  check(
    'refund',
    'Salary',
    'Swiggy',
    25.1,
    'Refund received',
    '₹25.10 refunded by Swiggy',
  );
  check(
    'expense',
    'Food',
    'Zomato',
    149.75,
    'Expense recorded',
    '₹149.75 spent at Zomato',
  );
  check(
    'transfer',
    'Others',
    'You',
    200,
    'Transfer recorded',
    '₹200.00 transferred',
  );
  check(
    'cash_withdrawal',
    'Others',
    'Unknown',
    150,
    'Cash withdrawal',
    '₹150.00 withdrawn',
  );
}
