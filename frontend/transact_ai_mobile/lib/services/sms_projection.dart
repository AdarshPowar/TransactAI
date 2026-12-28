import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';

/// A strict, lossy projection. No free-text capture, phone, balance or raw
/// reference crosses the network. Python validates money and computes totals.
class SmsProjection {
  final String description;
  final String? eventId;
  const SmsProjection._(this.description, this.eventId);

  static String _digest(String value) =>
      sha256.convert(utf8.encode(value)).toString();
  static const _merchants = [
    "airtel digital tv",
    "linkedin premium",
    "wellness forever",
    "apollo pharmacy",
    "cafe coffee day",
    "disney+ hotstar",
    "indian railways",
    "nature's basket",
    "youtube premium",
    "aster pharmacy",
    "baskin robbins",
    "natures basket",
    "reliance fresh",
    "biryani blues",
    "local grocery",
    "mahanagar gas",
    "microsoft 365",
    "pind balluchi",
    "adani total",
    "bharat taxi",
    "burger king",
    "dmart ready",
    "namma yatri",
    "petrol pump",
    "prime video",
    "water board",
    "bharat gas",
    "chai point",
    "haldiram's",
    "healthkart",
    "indian oil",
    "mcdonald's",
    "tata power",
    "bigbasket",
    "drmorepen",
    "freshmenu",
    "medibuddy",
    "pharmeasy",
    "pizza hut",
    "shopclues",
    "starbucks",
    "tata cliq",
    "theobroma",
    "uber eats",
    "bewakoof",
    "coursera",
    "domino's",
    "fabindia",
    "firstcry",
    "flipkart",
    "jiosaavn",
    "lenskart",
    "nilgiris",
    "railyway",
    "reliance",
    "snapdeal",
    "tata 1mg",
    "truemeds",
    "ubereats",
    "abhibus",
    "blinkit",
    "cityflo",
    "dish tv",
    "dropbox",
    "eatsure",
    "jiomart",
    "medplus",
    "nando's",
    "netflix",
    "netmeds",
    "spotify",
    "wendy's",
    "airtel",
    "amazon",
    "edison",
    "meesho",
    "myntra",
    "notion",
    "practo",
    "rapido",
    "redbus",
    "shuttl",
    "subway",
    "swiggy",
    "vijays",
    "voonik",
    "zomato",
    "adobe",
    "canva",
    "croma",
    "essar",
    "irctc",
    "koovs",
    "lupin",
    "metro",
    "moe's",
    "nykaa",
    "petro",
    "ratna",
    "shell",
    "slack",
    "yatri",
    "zepto",
    "ajio",
    "best",
    "biba",
    "bpcl",
    "bses",
    "gail",
    "hpcl",
    "iocl",
    "meds",
    "more",
    "mseb",
    "spar",
    "uber",
    "zoom",
    "1mg",
    "h&m",
    "jio",
    "kfc",
    "mgl",
    "mrt",
    "ola",
    "tds",
    "vi",
  ];
  static final _merchant = RegExp(
    r"\b(?:at|to|from|for|via)\s+(" +
        _merchants.map(RegExp.escape).join('|') +
        r")(?![\w@])",
  );
  static final _exclude = RegExp(
    r'\b(?:\d*otp\d*|one[ -]?time|verification|passcode|password|pin\d*|do not share|code|'
    r'failed|declined|unsuccessful|cancelled|canceled|rejected|pending|scheduled|'
    r'will|denied|not (?:been )?(?:debited|credited|processed|successful|charged|paid|received)|never|'
    r'request(?:ed)?|due|reminder|offer|pay now|mandate|on hold|initiated|'
    r'to be|processing|in progress|insufficient|upcoming|payment link|eligible|'
    r'up to|upto|has not gone through|could not|unable|unsuccessful)\b',
  );
  static final _money = RegExp(
    r'(?:₹|\b(?:rs\.?|inr\.?|rupees?))\s*[:=]?\s*([0-9]+(?:[.,][0-9]+)*)(?![\w]|[.,]\d)',
  );
  static final _aux = RegExp(
    r'\b(?:bal(?:ance)?|limit|outstanding|fee|fees|charges?|gst|tax|reward|'
    r'available funds|discount|ref|utr|rrn|account|a/c|card|order|invoice)'
    r'\b(?:[\s.:=#-]+(?:amount|amt|available|avail|is|now|of|in|no|number|id))*[\s.:=#-]*$',
  );
  static final _amount = RegExp(
    r'^(?:[0-9]{1,10}|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]{1,2})?$',
  );
  static final _reference = RegExp(
    r'\b(?:utr|rrn|(?:upi\s*)?ref(?:erence)?|(?:upi|txn|transaction|payment|bank)\s*id|'
    r'(?:txn|transaction)\s*(?:no|number))\b[\s.:=#/-]*(?:(?:no|number|id)\b[\s.:=#/-]*)?'
    r'([a-z0-9][a-z0-9-]{5,47})(?![\w@-])',
  );

  static final _random = Random.secure();
  static String newEventId() => List.generate(
    32,
    (_) => _random.nextInt(256).toRadixString(16).padLeft(2, '0'),
  ).join();

  // Only a complete, trailing boilerplate sentence can be discarded. Codes,
  // amounts, payment requests and failure qualifiers must survive rejection.
  static final _footer = RegExp(
    r'[.!;]\s*(?:(?:never|do not) share (?:your )?(?:otp|pin)(?:/(?:otp|pin))?(?: with anyone)?|'
    r'payment due date is (?:0?[1-9]|[12]\d|3[01]) (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?: 20\d\d)?)[.!]?$',
  );
  static final _posted = RegExp(
    r'\b(?:debited|paid|spent|charged|credited|received|deposited|refunded|withdrawn)\b',
  );

  static SmsProjection? parse(String source, {String? eventId}) {
    if (source.isEmpty || source.length > 2048) return null;
    var text = source.toLowerCase().replaceAll(RegExp(r'\s+'), ' ').trim();
    if (_posted.hasMatch(text)) text = text.replaceFirst(_footer, '');
    if (_exclude.hasMatch(text)) {
      return null;
    }
    final values = <String>{};
    for (final m in _money.allMatches(text)) {
      if (_aux.hasMatch(text.substring(0, m.start)) ||
          RegExp(
            r'^\s*(?:is (?:your )?(?:available )?bal(?:ance)?|outstanding|credit limit|service charges?|gst)\b',
          ).hasMatch(text.substring(m.end))) {
        continue;
      }
      final raw = m[1]!;
      if (!_amount.hasMatch(raw)) return null;
      values.add(raw.replaceAll(',', ''));
    }
    if (values.length != 1) return null;
    final money = 'INR ${values.single}';
    bool has(String expression) =>
        RegExp(r'\b(?:' + expression + r')\b').hasMatch(text);
    final incoming = has(r'credited|received|deposited|upi[/ ]cr|credit of');
    final outgoing = has(
      r'debited|paid|spent|sent|purchased|deducted|charged|transferred to|payment (?:to|made|successful)|debit of|bought|card.{0,32}used for',
    );
    final refund = has(r'refund(?:ed)?|reversal|reversed|chargeback');
    String description;
    if (refund && (incoming || has('refunded|reversed'))) {
      description = 'Refund of $money credited';
    } else if (refund) {
      return null;
    } else if (has(
      'self[ -]?transfer|own account|between your accounts|to self',
    )) {
      description = 'Self transfer of $money';
    } else if (has('cash withdrawal|withdrawn|atm withdrawal|atm cash')) {
      description = 'Cash withdrawal of $money';
    } else if (incoming && !outgoing) {
      description = has('salary|payroll')
          ? 'Salary of $money credited'
          : '$money credited';
    } else if (outgoing &&
        (!incoming || has(r'debited\b.*(?:\band|&)\s+.+\bcredited'))) {
      description = 'Paid $money';
    } else {
      return null;
    }
    final merchant = _merchant.firstMatch(text)?[1];
    if (merchant != null) {
      final name = merchant[0].toUpperCase() + merchant.substring(1);
      description += incoming ? ' from $name' : ' at $name';
    }
    String? reference;
    for (final m in _reference.allMatches(text)) {
      if (!RegExp(r'\d').hasMatch(m[1]!)) continue;
      reference ??= m[1]!;
      if (m[0]!.startsWith(RegExp(r'(?:utr|rrn|upi ref)'))) {
        reference = m[1]!;
        break;
      }
    }
    final id = reference != null
        ? 'bank-sha256:${_digest("bank:${refund ? 'refund' : 'posting'}:$reference")}'
        : eventId != null &&
              RegExp(r'^(?:bank-sha256:)?[a-f0-9]{64}$').hasMatch(eventId)
        ? eventId
        : eventId == null
        ? newEventId()
        : _digest('sms:$eventId');
    return SmsProjection._(description, id);
  }
}
