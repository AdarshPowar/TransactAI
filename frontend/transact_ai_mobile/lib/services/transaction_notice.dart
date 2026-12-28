/// Describe the posted direction. A model category is only a label.
({String title, String body}) transactionNotice(Map<String, dynamic> result) {
  final amount = '₹${(result['amount'] as num).toStringAsFixed(2)}';
  final name = (result['receiver'] ?? result['merchant'] ?? '').toString().trim();
  final hasName = !const {'', 'unknown', 'you'}.contains(name.toLowerCase());
  final category = (result['category'] ?? '').toString().toLowerCase();
  switch (result['transaction_type']) {
    case 'income':
      return (
        title: category == 'salary' ? 'Salary credited' : 'Income received',
        body: hasName ? '$amount received from $name' : '$amount credited',
      );
    case 'refund':
      return (
        title: 'Refund received',
        body: hasName ? '$amount refunded by $name' : '$amount refunded',
      );
    case 'expense':
      return (
        title: 'Expense recorded',
        body: hasName ? '$amount spent at $name' : '$amount spent',
      );
    case 'transfer':
      return (title: 'Transfer recorded', body: '$amount transferred');
    case 'cash_withdrawal':
      return (title: 'Cash withdrawal', body: '$amount withdrawn');
    default:
      return (title: 'Transaction recorded', body: amount);
  }
}
